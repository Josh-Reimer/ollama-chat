# SPDX-License-Identifier: GPL-3.0-or-later
"""Tools the model may call.

Tools marked ``sensitive`` can reveal or change something on the computer and are
only run after the user approves the call.
"""

import ast
import json
import math
import operator
import os
import time
import urllib.parse
from collections.abc import Callable
from dataclasses import dataclass
from gettext import gettext as _

from gi.repository import Gio, GLib

from .net import NetError, finish, run_in_thread
from .providers import CLOUD_URL, clean_url
from .searxng import SearxngError, SearxngServer

OUTPUT_LIMIT = 20000
COMMAND_TIMEOUT = 120


class ToolError(Exception):
    pass


@dataclass
class Tool:
    name: str
    title: str
    description: str
    parameters: dict
    run: Callable
    sensitive: bool = False
    subtitle: str = ""
    server: str = ""  # set for tools from an MCP server

    def definition(self):
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _schema(required=(), **properties):
    return {
        "type": "object",
        "properties": {
            name: {"type": kind, "description": description}
            for name, (kind, description) in properties.items()
        },
        "required": list(required),
    }


def clip(text, limit=OUTPUT_LIMIT):
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n[truncated: {len(text) - limit} more characters]"


# Calculator

_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}
_FUNCTIONS = {
    name: getattr(math, name)
    for name in (
        "sqrt sin cos tan asin acos atan atan2 log log2 log10 exp floor ceil "
        "degrees radians hypot"
    ).split()
} | {"abs": abs, "round": round, "min": min, "max": max}
_CONSTANTS = {"pi": math.pi, "e": math.e, "tau": math.tau}


def _power(base, exponent):
    if abs(exponent) > 1000 or abs(base) > 1e100:
        raise ToolError("numbers are too large")
    return base**exponent


def calculate(expression):
    """Evaluate arithmetic without exposing Python's eval()."""
    if len(expression) > 500:
        raise ToolError("the expression is too long")

    def evaluate(node):
        match node:
            case ast.Expression():
                return evaluate(node.body)
            case ast.Constant(value=int() | float()):
                return node.value
            case ast.Name(id=name) if name in _CONSTANTS:
                return _CONSTANTS[name]
            case ast.BinOp(op=ast.Pow()):
                return _power(evaluate(node.left), evaluate(node.right))
            case ast.BinOp() | ast.UnaryOp() if type(node.op) in _OPERATORS:
                function = _OPERATORS[type(node.op)]
                if isinstance(node, ast.UnaryOp):
                    return function(evaluate(node.operand))
                return function(evaluate(node.left), evaluate(node.right))
            case ast.Call(func=ast.Name(id=name), keywords=[]) if name in _FUNCTIONS:
                return _FUNCTIONS[name](*map(evaluate, node.args))
        raise ToolError("only numbers, + - * / // % ** and math functions are allowed")

    try:
        tree = ast.parse(expression.replace("^", "**").strip(), mode="eval")
        return str(evaluate(tree))
    except (SyntaxError, ArithmeticError, ValueError, TypeError) as error:
        raise ToolError(f"cannot evaluate: {error}") from error


# Files and commands


def _path(path):
    return os.path.abspath(os.path.expanduser(path))


def _read_file(path):
    path = _path(path)
    if not os.path.isfile(path):  # also avoids blocking on devices and pipes
        raise ToolError(f"{path} is not a regular file")
    with open(path, "rb") as file:
        data = file.read(OUTPUT_LIMIT * 4 + 1)
    if b"\0" in data:
        raise ToolError(f"{path} is a binary file")
    return clip(data.decode("utf-8", "replace"))


def _list_directory(path):
    path = _path(path)
    with os.scandir(path) as entries:
        names = sorted(e.name + ("/" if e.is_dir() else "") for e in entries)
    return clip(path + ":\n" + ("\n".join(names) or "(empty)"))


def _write_file(path, content):
    path = _path(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as file:
        file.write(content)
    return f"Wrote {len(content)} characters to {path}"


async def _run_command(command):
    # setsid puts everything in one process group, so a timeout or a cancelled chat
    # also stops the children; timeout(1) escalates to SIGKILL.
    process = Gio.Subprocess.new(
        ["timeout", "-k", "5", str(COMMAND_TIMEOUT), "sh", "-c", command],
        Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_MERGE,
    )
    try:
        _ok, output, _err = await finish(process.communicate_async(None))
    except BaseException:
        process.send_signal(15)  # forwarded by timeout(1) to the command
        raise
    text = clip(output.get_data().decode("utf-8", "replace") if output else "")
    status = process.get_exit_status() if process.get_if_exited() else -1
    if status == 124:
        text += f"\n[stopped after {COMMAND_TIMEOUT} seconds]"
    return f"Exit status: {status}\n{text}"


class ToolBox:
    """Collects the enabled tools and runs them."""

    def __init__(self, http, store, settings, get_api_key, mcp):
        self.http = http
        self.store = store
        self.settings = settings
        self.get_api_key = get_api_key
        self.mcp = mcp
        self.searxng = SearxngServer(http)

        async def now():
            return time.strftime("%A, %Y-%m-%d %H:%M:%S %Z (UTC%z)")

        async def calculator(expression):
            return calculate(str(expression))

        async def read_file(path):
            return await run_in_thread(_read_file, path)

        async def list_directory(path="~"):
            return await run_in_thread(_list_directory, path)

        async def write_file(path, content):
            return await run_in_thread(_write_file, path, content)

        async def web_search(query, max_results=5):
            count = max(1, min(int(max_results), 10))
            if self.settings.get_string("search-provider") != "ollama":
                results = await self._searxng(query, count)
            else:
                data = await self._web(
                    "web_search", {"query": query, "max_results": count}
                )
                results = data.get("results") or []
            return (
                "\n\n".join(
                    f"{r.get('title') or ''}\n{r.get('url') or ''}\n"
                    + clip(r.get("content") or "", 2000)
                    for r in results
                )
                or "No results."
            )

        async def web_fetch(url):
            data = await self._web("web_fetch", {"url": url})
            return clip(f"{data.get('title', '')}\n\n{data.get('content', '')}")

        async def save_memory(content):
            if len(content) > 500:
                raise ToolError("memories must be shorter than 500 characters")
            if self.store.add_memory(content, "model"):
                return "Saved."
            return "This was already saved."

        async def forget_memory(memory_id):
            if self.store.delete_memory(int(memory_id)):
                return "Deleted."
            raise ToolError("there is no memory with that number")

        self.builtin = [
            Tool(
                "get_current_time",
                _("Current Time"),
                "Get the current local date and time.",
                _schema(),
                now,
                subtitle=_("Tell the model the date and time"),
            ),
            Tool(
                "calculate",
                _("Calculator"),
                "Evaluate an arithmetic expression exactly, e.g. sqrt(2) * 3**4.",
                _schema(["expression"], expression=("string", "The expression")),
                calculator,
                subtitle=_("Exact arithmetic"),
            ),
            Tool(
                "web_search",
                _("Web Search"),
                "Search the web. Returns titles, addresses and excerpts.",
                _schema(
                    ["query"],
                    query=("string", "What to search for"),
                    max_results=("integer", "Number of results, 1 to 10"),
                ),
                web_search,
                subtitle=_("Uses the search service chosen below"),
            ),
            Tool(
                "web_fetch",
                _("Read Web Pages"),
                "Fetch the text of a web page.",
                _schema(["url"], url=("string", "Address of the page")),
                web_fetch,
                subtitle=_("Uses Ollama’s service, needs an Ollama API key"),
            ),
            Tool(
                "list_directory",
                _("List Folders"),
                "List the files in a folder on the user's computer.",
                _schema(["path"], path=("string", "Folder path, ~ is allowed")),
                list_directory,
                sensitive=True,
                subtitle=_("Asks before each use"),
            ),
            Tool(
                "read_file",
                _("Read Files"),
                "Read a text file on the user's computer.",
                _schema(["path"], path=("string", "File path, ~ is allowed")),
                read_file,
                sensitive=True,
                subtitle=_("Asks before each use"),
            ),
            Tool(
                "write_file",
                _("Write Files"),
                "Create or replace a text file on the user's computer.",
                _schema(
                    ["path", "content"],
                    path=("string", "File path, ~ is allowed"),
                    content=("string", "The complete new content"),
                ),
                write_file,
                sensitive=True,
                subtitle=_("Asks before each use"),
            ),
            Tool(
                "run_command",
                _("Run Commands"),
                "Run a shell command on the user's Linux computer and return its "
                "output. There is no terminal, so it must not need any input.",
                _schema(["command"], command=("string", "Command line for sh")),
                _run_command,
                sensitive=True,
                subtitle=_("Asks before each use"),
            ),
        ]
        self.memory_tools = [
            Tool(
                "save_memory",
                _("Save Memory"),
                "Save a lasting fact about the user, such as a preference, their name "
                "or an ongoing project, for use in future conversations. Only save "
                "what the user stated and will still matter later. Never save "
                "passwords or other secrets.",
                _schema(["content"], content=("string", "One short, complete fact")),
                save_memory,
            ),
            Tool(
                "forget_memory",
                _("Forget Memory"),
                "Delete a saved memory when it is wrong or the user asks for it.",
                _schema(
                    ["memory_id"],
                    memory_id=("integer", "The number in brackets before the memory"),
                ),
                forget_memory,
            ),
        ]

    async def _web(self, endpoint, body):
        key = self.get_api_key()
        if not key:
            raise ToolError("web access needs an Ollama API key, set in Preferences")
        return await self.http.json(
            "POST",
            f"{CLOUD_URL}/api/{endpoint}",
            body,
            {"Authorization": f"Bearer {key}"},
        )

    async def _searxng(self, query, count):
        if self.settings.get_string("search-provider") == "bundled":
            try:
                url = await self.searxng.ensure()
            except SearxngError as error:
                raise ToolError(str(error)) from error
        else:
            url = self.settings.get_string("searxng-url")
            url = clean_url(url).removesuffix("/search")
        if not url:
            raise ToolError("the SearXNG address is not set in Preferences")
        parameters = urllib.parse.urlencode({"q": query, "format": "json"})
        try:
            data = await self.http.json("GET", f"{url}/search?{parameters}")
        except NetError as error:
            if error.status == 403:
                raise ToolError(
                    "SearXNG refused the request. Its settings.yml must list json "
                    "under search: formats:"
                ) from error
            if error.status == 429:
                raise ToolError(
                    "SearXNG is limiting requests. Its limiter may be blocking apps"
                ) from error
            raise ToolError(f"SearXNG at {url}: {error}") from error
        results = data.get("results") or []
        failed = data.get("unresponsive_engines") or []
        if not results and failed:
            # Otherwise the model would conclude that nothing exists.
            reasons = ", ".join(": ".join(map(str, engine)) for engine in failed)
            raise ToolError(f"SearXNG's search engines failed ({reasons})")
        return results[:count]

    def is_enabled(self, name):
        return name not in self.settings.get_strv("disabled-tools")

    def set_enabled(self, name, enabled):
        disabled = set(self.settings.get_strv("disabled-tools")) - {name}
        if not enabled:
            disabled.add(name)
        self.settings.set_strv("disabled-tools", sorted(disabled))

    def missing(self, name):
        """Return what a tool still needs before it can be used, or ""."""
        uses_ollama = name == "web_fetch" or (
            name == "web_search"
            and self.settings.get_string("search-provider") == "ollama"
        )
        if uses_ollama and not self.get_api_key():
            return _("Needs an Ollama API key")
        return ""

    async def available(self, tools=True, memory=True):
        """Return the usable tools by name, starting MCP servers when needed."""
        result = []
        if tools:
            result += [
                t
                for t in self.builtin
                if self.is_enabled(t.name) and not self.missing(t.name)
            ]
            result += await self.mcp.tools()
        if memory:
            result += self.memory_tools
        return {tool.name: tool for tool in result}

    async def run(self, tool, arguments):
        """Run a tool. Returns (text, is_error); failures go back to the model."""
        try:
            if "_invalid_json" in arguments:
                raise ToolError("the arguments were not valid JSON")
            allowed = tool.parameters.get("properties", {})
            missing = [
                name
                for name in tool.parameters.get("required", [])
                if name not in arguments
            ]
            if missing:
                raise ToolError("missing arguments: " + ", ".join(missing))
            if not tool.server:  # models sometimes invent extra arguments
                arguments = {k: v for k, v in arguments.items() if k in allowed}
            return await tool.run(**arguments), False
        except GLib.Error as error:
            return f"Error: {error.message}", True
        except Exception as error:  # noqa: BLE001 - reported to the model
            return f"Error: {error}", True


def describe_call(arguments):
    """Readable form of the arguments, for approval and tool cards."""
    if len(arguments) == 1:
        value = next(iter(arguments.values()))
        if isinstance(value, str):
            return value
    return json.dumps(arguments, indent=2, ensure_ascii=False)
