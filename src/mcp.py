# SPDX-License-Identifier: GPL-3.0-or-later
"""Minimal Model Context Protocol client for local (stdio) servers."""

import asyncio
import json
import logging
import re

from gi.repository import Gio, GLib

from .alf import encode_fields
from .net import iter_lines, spawn

log = logging.getLogger(__name__)
PROTOCOL = "2025-06-18"


class McpError(Exception):
    pass


class McpServer:
    def __init__(self, name, command, version):
        self.name = name
        self.command = command
        self.version = version
        self.process = None
        self.pending = {}
        self.next_id = 0
        self.tools = []

    async def start(self):
        try:
            _ok, argv = GLib.shell_parse_argv(self.command)
            self.process = Gio.Subprocess.new(
                argv, Gio.SubprocessFlags.STDIN_PIPE | Gio.SubprocessFlags.STDOUT_PIPE
            )
        except GLib.Error as error:
            raise McpError(error.message) from error
        spawn(self._read())
        try:
            await self.request(
                "initialize",
                {
                    "protocolVersion": PROTOCOL,
                    "capabilities": {},
                    "clientInfo": {"name": "ollama-chat", "version": self.version},
                },
                timeout=60,  # npx and uvx download the server on first use
            )
            self._send({"method": "notifications/initialized"})
            cursor = None
            while True:
                page = await self.request(
                    "tools/list", {"cursor": cursor} if cursor else {}
                )
                self.tools += page.get("tools", [])
                cursor = page.get("nextCursor")
                if not cursor:
                    break
        except BaseException:
            self.stop()
            raise

    @property
    def running(self):
        return self.process is not None

    def stop(self):
        if self.process:
            self.process.send_signal(15)
            self.process = None
        for future in self.pending.values():
            if not future.done():
                future.set_exception(McpError(f"{self.name} stopped"))
        self.pending.clear()

    def _send(self, message):
        if not self.process:
            raise McpError(f"{self.name} is not running")
        line = json.dumps({"jsonrpc": "2.0", **message}) + "\n"
        try:
            self.process.get_stdin_pipe().write_all(line.encode(), None)
        except GLib.Error as error:
            raise McpError(error.message) from error

    async def request(self, method, params, timeout=120):
        self.next_id += 1
        request_id = self.next_id
        future = asyncio.get_running_loop().create_future()
        self.pending[request_id] = future
        try:
            self._send({"id": request_id, "method": method, "params": params})
            return await asyncio.wait_for(future, timeout)
        except TimeoutError as error:
            raise McpError(f"{self.name} did not answer in time") from error
        finally:
            self.pending.pop(request_id, None)

    async def _read(self):
        try:
            async for line in iter_lines(self.process.get_stdout_pipe()):
                try:
                    message = json.loads(line)
                except ValueError:
                    continue  # some servers log to stdout
                if not isinstance(message, dict):
                    continue
                if "method" in message:
                    if "id" in message:  # a request from the server
                        reply = (
                            {"result": {}}
                            if message["method"] == "ping"
                            else {"error": {"code": -32601, "message": "Not supported"}}
                        )
                        self._send({"id": message["id"], **reply})
                    continue
                future = self.pending.get(message.get("id"))
                if future and not future.done():
                    if "error" in message:
                        future.set_exception(
                            McpError(message["error"].get("message", "Unknown error"))
                        )
                    else:
                        future.set_result(message.get("result") or {})
        except (GLib.Error, McpError) as error:
            log.warning("MCP server %s: %s", self.name, error)
        finally:
            self.stop()

    async def call(self, tool, arguments):
        result = await self.request(
            "tools/call", {"name": tool, "arguments": arguments}
        )
        text = "\n".join(
            part.get("text", f"[{part.get('type', 'unknown')} content]")
            for part in result.get("content", [])
        )
        data = result.get("structuredContent")
        if data and (not text or _is_json_of(text, data)):
            text = encode_fields(data)
        if result.get("isError"):
            raise McpError(text or "The tool failed")
        return text


def _is_json_of(text, data):
    """Whether the text only repeats the data. Other JSON, such as the contents of a
    file, must reach the model unchanged."""
    try:
        return json.loads(text) == data
    except ValueError:
        return False


class McpManager:
    def __init__(self, store, version):
        self.store = store
        self.version = version
        self.servers = {}  # id -> McpServer
        self.errors = {}  # id -> text, shown in Preferences
        self.lock = None

    async def refresh(self):
        """Start newly enabled servers and stop removed ones."""
        self.lock = self.lock or asyncio.Lock()
        async with self.lock:
            wanted = {s["id"]: s for s in self.store.mcp_servers() if s["enabled"]}
            for server_id, server in list(self.servers.items()):
                config = wanted.get(server_id)
                if (
                    not config
                    or not server.running
                    or (server.name, server.command)
                    != (config["name"], config["command"])
                ):
                    server.stop()
                    del self.servers[server_id]

            async def start(server_id, config):
                server = McpServer(config["name"], config["command"], self.version)
                try:
                    await server.start()
                    self.servers[server_id] = server
                    self.errors.pop(server_id, None)
                except McpError as error:
                    self.errors[server_id] = str(error)
                    log.warning("MCP server %s: %s", config["name"], error)

            await asyncio.gather(
                *(start(i, c) for i, c in wanted.items() if i not in self.servers)
            )

    async def tools(self):
        from .tools import Tool, clip

        await self.refresh()
        result = []
        for server in self.servers.values():
            prefix = re.sub(r"\W+", "_", server.name.lower()).strip("_")
            for item in server.tools:
                name = item["name"]

                async def run(_server=server, _name=name, **arguments):
                    return clip(await _server.call(_name, arguments))

                result.append(
                    Tool(
                        f"{prefix}__{re.sub(r'[^\w-]', '_', name)}"[:64],
                        item.get("title") or name,
                        item.get("description", ""),
                        item.get("inputSchema") or {"type": "object", "properties": {}},
                        run,
                        sensitive=True,
                        server=server.name,
                    )
                )
        return result

    def stop(self):
        for server in self.servers.values():
            server.stop()
        self.servers.clear()
