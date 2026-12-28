# SPDX-License-Identifier: GPL-3.0-or-later
"""Chat backends: Ollama (cloud and local) and LM Studio."""

import json
import time
import uuid
from dataclasses import dataclass, field
from gettext import gettext as _

from .net import NetError

CLOUD_URL = "https://ollama.com"


@dataclass
class Model:
    provider: str
    name: str
    capabilities: set | None = None  # None: unknown
    context_length: int = 0
    detail: str = ""
    remote: bool = False  # a cloud model proxied through the local server

    def supports(self, capability):
        """Unknown capabilities count as unsupported, as guessing causes errors."""
        return capability in (self.capabilities or ())


@dataclass
class ChatRequest:
    model: str
    messages: list
    tools: list = field(default_factory=list)
    think: object = None  # None, bool or "low"/"medium"/"high"
    options: dict = field(default_factory=dict)  # temperature, top_p, num_ctx


def clean_url(url):
    url = url.strip().rstrip("/")
    for suffix in ("/api", "/v1"):
        url = url.removesuffix(suffix)
    if url and "://" not in url:
        url = "http://" + url
    return url


class Provider:
    id = ""
    name = ""
    chat_path = ""
    can_render = False  # can report the fully templated prompt

    def __init__(self, http, url, api_key=""):
        self.http = http
        self.url = clean_url(url)
        self.api_key = api_key

    @property
    def headers(self):
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    @property
    def chat_url(self):
        return self.url + self.chat_path

    def explain(self, error):
        """Turn a transport error into something actionable."""
        if error.status in (401, 403):
            return _(
                "{provider} rejected the API key. Check it in Preferences."
            ).format(provider=self.name)
        if error.status:
            return f"{self.name}: {error}"
        return _("Could not reach {provider} at {url}: {error}").format(
            provider=self.name, url=self.url, error=error
        )

    async def describe(self, model):
        """Fill in capabilities that the model list did not include."""

    async def render_prompt(self, body):
        return None


class OllamaProvider(Provider):
    chat_path = "/api/chat"

    def __init__(self, http, url, api_key="", cloud=False):
        super().__init__(http, url, api_key)
        self.cloud = cloud
        self.id = "ollama-cloud" if cloud else "ollama"
        self.name = _("Ollama Cloud") if cloud else _("Ollama")
        self.can_render = not cloud

    async def list_models(self):
        data = await self.http.json("GET", self.url + "/api/tags", headers=self.headers)
        models = []
        for item in data.get("models") or []:
            capabilities = item.get("capabilities")
            if capabilities and "completion" not in capabilities:
                continue  # embedding model
            details = item.get("details") or {}
            models.append(
                Model(
                    self.id,
                    item["name"],
                    set(capabilities) if capabilities else None,
                    remote=bool(item.get("remote_host")),
                    detail=" · ".join(
                        filter(
                            None,
                            (
                                details.get("parameter_size") if not self.cloud else "",
                                details.get("quantization_level"),
                            ),
                        )
                    ),
                )
            )
        return sorted(models, key=lambda m: m.name)

    async def describe(self, model):
        if model.capabilities is not None and model.context_length:
            return
        data = await self.http.json(
            "POST", self.url + "/api/show", {"model": model.name}, self.headers
        )
        model.capabilities = set(data.get("capabilities") or [])
        for key, value in (data.get("model_info") or {}).items():
            if key.endswith(".context_length"):
                model.context_length = value

    def build_body(self, request):
        messages = []
        for message in request.messages:
            entry = {k: v for k, v in message.items() if k != "tool_call_id"}
            if "tool_calls" in entry:
                entry["tool_calls"] = [
                    {"function": {"name": c["name"], "arguments": c["arguments"]}}
                    for c in entry["tool_calls"]
                ]
            messages.append(entry)
        body = {"model": request.model, "messages": messages, "stream": True}
        if request.tools:
            body["tools"] = request.tools
        if request.think is not None:
            body["think"] = request.think
        options = dict(request.options)
        if self.cloud:
            options.pop("num_ctx", None)  # cloud models always use their full context
        if options:
            body["options"] = options
        return body

    async def stream(self, body, on_raw=None):
        """Yield (kind, value): thinking, content, tool_call or stats."""
        finished = False
        async for line in self.http.lines(self.chat_url, body, self.headers):
            if not line.strip():
                continue
            if on_raw:
                on_raw(line)
            data = json.loads(line)
            if data.get("error"):
                raise NetError(str(data["error"]), 500)
            message = data.get("message") or {}
            if message.get("thinking"):
                yield "thinking", message["thinking"]
            if message.get("content"):
                yield "content", message["content"]
            for call in message.get("tool_calls") or []:
                function = call.get("function") or {}
                yield (
                    "tool_call",
                    {
                        # Older servers send no id; one is needed to match results.
                        "id": call.get("id") or "call_" + uuid.uuid4().hex[:8],
                        "name": function.get("name", ""),
                        "arguments": function.get("arguments") or {},
                    },
                )
            if data.get("done"):
                finished = True
                seconds = data.get("eval_duration", 0) / 1e9
                tokens = data.get("eval_count", 0)
                yield (
                    "stats",
                    {
                        "prompt_tokens": data.get("prompt_eval_count", 0),
                        "output_tokens": tokens,
                        "tokens_per_second": tokens / seconds if seconds else 0,
                        "load_seconds": data.get("load_duration", 0) / 1e9,
                        "finish_reason": data.get("done_reason", ""),
                    },
                )
        if not finished:
            raise NetError(
                _("The connection closed before the reply was complete"), 500
            )

    async def render_prompt(self, body):
        """Ask the server for the prompt after its chat template was applied.

        Uses Ollama's render-only debug flag: nothing is generated. num_predict
        limits the damage on servers too old to know the flag.
        """
        if not self.can_render:
            return None
        body = dict(body, stream=False, _debug_render_only=True)
        body["options"] = dict(body.get("options", {}), num_predict=1)
        data = await self.http.json(
            "POST", self.chat_url, body, self.headers, slow=True
        )
        return (data.get("_debug_info") or {}).get("rendered_template")


class LMStudioProvider(Provider):
    """LM Studio, or any other server with an OpenAI-compatible API."""

    id = "lmstudio"
    name = "LM Studio"
    chat_path = "/v1/chat/completions"

    async def list_models(self):
        try:
            # The native API reports capabilities; the compatible one does not.
            data = await self.http.json(
                "GET", self.url + "/api/v0/models", headers=self.headers
            )
            items = data["data"]
        except (NetError, KeyError, TypeError) as error:
            if isinstance(error, NetError) and not error.status:
                raise
            data = await self.http.json(
                "GET", self.url + "/v1/models", headers=self.headers
            )
            items = data.get("data") or []
        models = []
        for item in items:
            kind = item.get("type", "")
            if "embedding" in kind or "embed" in item["id"]:
                continue
            capabilities = None
            if kind:
                capabilities = {"completion"}
                if "tool_use" in (item.get("capabilities") or []):
                    capabilities.add("tools")
                if kind == "vlm":
                    capabilities.add("vision")
            models.append(
                Model(
                    self.id,
                    item["id"],
                    capabilities,
                    item.get("loaded_context_length")
                    or item.get("max_context_length")
                    or 0,
                    item.get("quantization", ""),
                )
            )
        return sorted(models, key=lambda m: m.name)

    async def describe(self, model):
        if model.capabilities is None:
            # Not LM Studio's own API, so nothing to ask. OpenAI-compatible servers
            # commonly accept tools and images.
            model.capabilities = {"completion", "tools", "vision"}

    def build_body(self, request):
        messages = []
        for message in request.messages:
            entry = {"role": message["role"], "content": message["content"]}
            if message.get("images"):
                entry["content"] = [{"type": "text", "text": message["content"]}] + [
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:{_mime(image)};base64,{image}"},
                    }
                    for image in message["images"]
                ]
            if message.get("tool_calls"):
                entry["tool_calls"] = [
                    {
                        "id": c["id"],
                        "type": "function",
                        "function": {
                            "name": c["name"],
                            "arguments": json.dumps(c["arguments"]),
                        },
                    }
                    for c in message["tool_calls"]
                ]
            if message["role"] == "tool":
                entry["tool_call_id"] = message["tool_call_id"]
            messages.append(entry)
        body = {
            "model": request.model,
            "messages": messages,
            "stream": True,
            "stream_options": {"include_usage": True},
        }
        if request.tools:
            body["tools"] = request.tools
        if isinstance(request.think, str):
            body["reasoning_effort"] = request.think
        for key in ("temperature", "top_p"):  # context size is set when loading
            if key in request.options:
                body[key] = request.options[key]
        return body

    async def stream(self, body, on_raw=None):
        calls = {}
        usage = {}
        reason = ""
        first = None
        async for line in self.http.lines(self.chat_url, body, self.headers):
            if not line.startswith("data:"):
                continue
            if on_raw:
                on_raw(line)
            payload = line[5:].strip()
            if payload == "[DONE]":
                break
            data = json.loads(payload)
            if data.get("error"):
                error = data["error"]
                raise NetError(
                    error.get("message", "") if isinstance(error, dict) else str(error),
                    500,
                )
            usage = data.get("usage") or usage
            for choice in data.get("choices") or []:
                delta = choice.get("delta") or {}
                first = first or time.monotonic()
                # The field name depends on the server version and the model.
                thinking = delta.get("reasoning_content") or delta.get("reasoning")
                if isinstance(thinking, str) and thinking:
                    yield "thinking", thinking
                if delta.get("content"):
                    yield "content", delta["content"]
                for part in delta.get("tool_calls") or []:
                    call = calls.setdefault(
                        part.get("index", 0), {"id": "", "name": "", "arguments": ""}
                    )
                    function = part.get("function") or {}
                    call["id"] = part.get("id") or call["id"]
                    call["name"] = function.get("name") or call["name"]
                    call["arguments"] += function.get("arguments") or ""
                reason = choice.get("finish_reason") or reason
        if not reason:
            raise NetError(
                _("The connection closed before the reply was complete"), 500
            )
        for call in calls.values():
            try:
                arguments = json.loads(call["arguments"] or "{}")
            except ValueError:
                arguments = {"_invalid_json": call["arguments"]}
            yield (
                "tool_call",
                {
                    "id": call["id"] or "call_" + uuid.uuid4().hex[:8],
                    "name": call["name"],
                    "arguments": arguments,
                },
            )
        tokens = usage.get("completion_tokens", 0)
        seconds = time.monotonic() - first if first else 0
        yield (
            "stats",
            {
                "prompt_tokens": usage.get("prompt_tokens", 0),
                "output_tokens": tokens,
                "tokens_per_second": tokens / seconds if seconds else 0,
                "finish_reason": reason,
            },
        )


def _mime(image):
    """Identify a base64 image by its first bytes."""
    for prefix, mime in (
        ("/9j/", "image/jpeg"),
        ("R0lG", "image/gif"),
        ("UklG", "image/webp"),
    ):
        if image.startswith(prefix):
            return mime
    return "image/png"
