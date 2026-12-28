# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs a conversation turn: prompt, streaming, tools, repeat."""

import asyncio
import json
import logging
import time

from . import alf
from .net import NetError
from .prompt import build_prompt, find_personality
from .providers import ChatRequest
from .store import Message

log = logging.getLogger(__name__)

TITLE_PROMPT = (
    "Write a title of at most six words for the conversation below. Reply with the "
    "title only, in the language of the conversation, without quotes.\n\n"
)


ANSWER_NOW = (
    "[Automatic note from the chat app, not written by the user] You have no tool calls "
    "left for this reply. Do not call or ask for tools. Answer the user's last message "
    "now, using what you have found so far, and say briefly what you could not find out."
)


class Engine:
    def __init__(self, store, settings, models, toolbox, devlog):
        self.store = store
        self.settings = settings
        self.models = models  # ModelRegistry
        self.toolbox = toolbox
        self.devlog = devlog

    def system_prompt(self, conv):
        if conv.system_prompt is not None:
            return conv.system_prompt
        return self.settings.get_string("system-prompt")

    async def prepare(self, conv, history, answer_now=False):
        """Return (provider, body, prompt, tools) for the next request."""
        provider = self.models.provider(conv.provider)
        model = self.models.find(conv.provider, conv.model)
        if provider is None or model is None:
            raise NetError(f"{conv.model or 'The model'} is not available")
        await provider.describe(model)

        use_memory = self.settings.get_boolean("memory-enabled")
        tools = {}
        wants_tools = conv.options.get("tools", False)
        # Calls are plain text, so any model can try. Models that were never trained to
        # use tools are only bothered with them when the user asks for it.
        if wants_tools or model.supports("tools"):
            tools = await self.toolbox.available(
                tools=wants_tools,
                memory=use_memory and self.settings.get_boolean("memory-tools"),
            )
        prompt = build_prompt(
            history,
            self.system_prompt(conv),
            find_personality(self.store, conv.personality)["prompt"],
            self.store.memories() if use_memory else (),
            self.settings.get_boolean("include-date"),
            alf.describe_tools(tools.values()) if tools else "",
        )
        prompt.messages = alf.encode_messages(prompt.messages)
        if answer_now:
            # The tool list stays, as changing the start of the prompt would make a
            # local server read everything again.
            prompt.messages.append({"role": "user", "content": ANSWER_NOW})
        options = {
            key: conv.options[key]
            for key in ("temperature", "top_p")
            if key in conv.options
        }
        options["num_ctx"] = conv.options.get(
            "num_ctx", self.settings.get_int("context-length")
        )
        if model.context_length:
            options["num_ctx"] = min(options["num_ctx"], model.context_length)
        think = conv.options.get("think")
        if not model.supports("thinking") and not isinstance(think, str):
            think = None
        elif not model.supports("thinking") and provider.id != "lmstudio":
            think = None
        body = provider.build_body(
            ChatRequest(
                conv.model,
                prompt.messages,
                think,
                options,
            )
        )
        return provider, body, prompt, tools

    async def _render(self, record, provider, body, model):
        if not provider.can_render or model.remote:
            record.render_note = "server"
            return
        try:
            record.rendered = await provider.render_prompt(body)
            record.render_note = "" if record.rendered else "unsupported"
        except NetError as error:
            record.render_note = str(error)
        record.emit("changed")

    async def preview(self, conv, history):
        """Log the next request for developer mode without sending it."""
        provider, body, prompt, _tools = await self.prepare(conv, history)
        record = self.devlog.add("preview", provider, conv.model, body, prompt)
        await self._render(
            record, provider, body, self.models.find(conv.provider, conv.model)
        )
        return record

    async def run(self, conv, history, view):
        """Answer the last message, appending to ``history``.

        ``view`` provides message_added(message), message_changed(message) and
        ``async approve(tool, arguments)``.
        """
        limit = self.settings.get_int("max-tool-rounds")
        rounds = 0
        answer_now = False
        while True:
            message = Message("assistant", data={"model": conv.model})
            self.store.add_message(conv.id, message)
            history.append(message)
            view.message_added(message)
            try:
                tools = await self._generate(conv, history, message, view, answer_now)
                if not _is_complete(message):
                    # An empty reply, or a request for tools after the last step.
                    message.content = ""
                    message.data = {"model": conv.model}
                    view.message_changed(message)
                    await self._generate(conv, history, message, view, True)
                    if not _is_complete(message):
                        message.data["unanswered"] = True
            except NetError as error:
                provider = self.models.provider(conv.provider)
                message.data["error"] = (
                    provider.explain(error) if provider else str(error)
                )
                return
            except asyncio.CancelledError:
                message.data["stopped"] = True
                raise
            except Exception as error:
                message.data["error"] = str(error)
                raise
            finally:
                self.store.update_message(message)
                view.message_changed(message)
            calls = message.data.get("tool_calls")
            if not calls:
                return
            for call in calls:
                await self._call_tool(conv, history, call, tools, view)
            rounds += 1
            answer_now = rounds >= limit

    async def _generate(self, conv, history, message, view, answer_now):
        provider, body, prompt, tools = await self.prepare(
            conv, history[:-1], answer_now
        )
        record = self.devlog.add("chat", provider, conv.model, body, prompt)
        if self.settings.get_boolean("developer-mode"):
            model = self.models.find(conv.provider, conv.model)
            await self._render(record, provider, body, model)
        content, thinking, calls = [], [], []
        saved = started = time.monotonic()
        stream = provider.stream(body, record.raw.append)
        parser = alf.Parser(tools) if tools else None
        try:
            async for kind, value in _parse(stream, parser, record):
                if kind == "stats":
                    message.data["stats"] = record.stats = value
                    value["total_seconds"] = time.monotonic() - started
                    continue
                if "first_token" not in message.data:
                    message.data["first_token"] = time.monotonic() - started
                if kind == "content":
                    content.append(value)
                    message.content = "".join(content)
                elif kind == "thinking":
                    thinking.append(value)
                    message.data["thinking"] = "".join(thinking)
                elif answer_now:
                    message.data["refused_call"] = True
                else:
                    calls.append(value)
                    message.data["tool_calls"] = calls
                view.message_changed(message)
                if time.monotonic() - saved > 1:  # lose little if we are killed
                    saved = time.monotonic()
                    self.store.update_message(message)
        except NetError as error:
            record.error = str(error)
            raise
        except asyncio.CancelledError:
            record.error = "Stopped by the user"
            raise
        finally:
            await stream.aclose()
            record.emit("changed")
        return tools

    async def _call_tool(self, conv, history, call, tools, view):
        tool = tools.get(call["name"])
        if call.get("error"):
            text, failed = f"Error: {call['error']}", True
        elif tool is None:
            text, failed = f"Error: there is no tool named {call['name']}", True
        elif tool.sensitive and not await view.approve(tool, call["arguments"]):
            text, failed = "The user declined this tool call.", True
        else:
            text, failed = await self.toolbox.run(tool, call["arguments"])
        result = Message(
            "tool",
            text,
            {
                "tool_name": call["name"],
                "tool_call_id": call["id"],
                "is_error": failed,
            },
        )
        self.store.add_message(conv.id, result)
        history.append(result)
        view.message_added(result)

    async def make_title(self, conv, history):
        """Ask the model to name the conversation. Returns None on failure."""
        text = "\n\n".join(
            f"{m.role}: {m.content[:1000]}"
            for m in history
            if m.role in ("user", "assistant") and m.content
        )
        provider = self.models.provider(conv.provider)
        model = self.models.find(conv.provider, conv.model)
        if not provider or not model:
            return None
        body = provider.build_body(
            ChatRequest(
                conv.model,
                [{"role": "user", "content": TITLE_PROMPT + text[:4000]}],
                think=False if model.supports("thinking") else None,
                # The same context size, or a local server would reload the model.
                options={
                    "num_ctx": conv.options.get(
                        "num_ctx", self.settings.get_int("context-length")
                    )
                },
            )
        )
        record = self.devlog.add("title", provider, conv.model, body)
        parts = []
        try:
            async for kind, value in provider.stream(body, record.raw.append):
                if kind == "content":
                    parts.append(value)
                elif kind == "stats":
                    record.stats = value
        except (NetError, json.JSONDecodeError) as error:
            record.error = str(error)
            return None
        finally:
            record.emit("changed")
        lines = "".join(parts).strip().splitlines()
        return lines[-1].strip(" \"'*#“”.")[:80] if lines else None


async def _parse(stream, parser, record):
    """Find the tool calls in the text of a provider's stream."""
    async for kind, value in stream:
        if kind == "content":
            record.output += value
            if parser:
                for event in parser.feed(value):
                    yield event
                if parser.done:
                    return
                continue
        elif kind == "builtin_call":
            record.output += f"\n(built-in function call: {value})\n"
            if parser:
                yield "tool_call", alf.refuse_builtin_call(value)
            continue
        elif kind == "stats" and parser:
            for event in parser.finish():
                yield event
        yield kind, value


def _is_complete(message):
    if message.data.get("refused_call"):
        return False
    return bool(message.content.strip() or message.data.get("tool_calls"))


class ModelRegistry:
    """Enabled providers and the models they offer."""

    def __init__(self, http, settings, keys):
        self.http = http
        self.settings = settings
        self.keys = keys
        self.providers = {}
        self.models = {}  # provider id -> list of Model
        self.errors = {}  # provider id -> text

    def configure(self):
        from .providers import CLOUD_URL, LMStudioProvider, OllamaProvider

        self.providers = {}
        if self.settings.get_boolean("cloud-enabled"):
            self.providers["ollama-cloud"] = OllamaProvider(
                self.http, CLOUD_URL, self.keys.get("ollama-cloud"), cloud=True
            )
        if self.settings.get_boolean("ollama-enabled"):
            self.providers["ollama"] = OllamaProvider(
                self.http, self.settings.get_string("ollama-url")
            )
        if self.settings.get_boolean("lmstudio-enabled"):
            self.providers["lmstudio"] = LMStudioProvider(
                self.http,
                self.settings.get_string("lmstudio-url"),
                self.keys.get("lmstudio"),
            )

    async def refresh(self):
        self.configure()
        providers = dict(self.providers)

        async def load(provider):
            if provider.id == "ollama-cloud" and not provider.api_key:
                return [], "no-key"
            try:
                return await provider.list_models(), ""
            except NetError as error:
                return [], provider.explain(error)

        results = await asyncio.gather(*map(load, providers.values()))
        self.models, self.errors = {}, {}
        for provider_id, (models, error) in zip(providers, results, strict=True):
            self.models[provider_id] = models
            if error:
                self.errors[provider_id] = error

    def provider(self, provider_id):
        return self.providers.get(provider_id)

    def find(self, provider_id, name):
        for model in self.models.get(provider_id, []):
            if model.name == name:
                return model
        return None

    def all(self):
        return [model for models in self.models.values() for model in models]
