# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes src/ importable as the ollama_chat package, and provides fake servers."""

import asyncio
import importlib.util
import json
import pathlib
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import ModuleType

SRC = pathlib.Path(__file__).resolve().parent.parent / "src"

if "ollama_chat" not in sys.modules:
    spec = importlib.util.spec_from_file_location(
        "ollama_chat", SRC / "__init__.py", submodule_search_locations=[str(SRC)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules["ollama_chat"] = module
    spec.loader.exec_module(module)

if not (SRC / "config.py").exists():
    config = ModuleType("ollama_chat.config")
    config.SEARXNG_DIR = str(SRC.parent / "vendor")
    sys.modules["ollama_chat.config"] = config

from gi.events import GLibEventLoopPolicy  # noqa: E402

asyncio.set_event_loop_policy(GLibEventLoopPolicy())


def run(coroutine):
    loop = asyncio.get_event_loop_policy().get_event_loop()
    return loop.run_until_complete(asyncio.wait_for(coroutine, 20))


class FakeServer:
    """Serves canned responses: path -> (status, body) or a list of them."""

    def __init__(self, routes):
        self.requests = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def reply(self):
                size = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(size)) if size else None
                outer.requests.append((self.path, body, dict(self.headers)))
                answer = routes.get(self.path, (404, "{}"))
                if isinstance(answer, list):
                    answer = answer.pop(0)
                status, text = answer
                data = text.encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            do_GET = do_POST = reply

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def ndjson(*items):
    return "".join(json.dumps(item) + "\n" for item in items)


def sse(*items):
    return "".join(f"data: {json.dumps(i)}\n\n" for i in items) + "data: [DONE]\n\n"
