# SPDX-License-Identifier: GPL-3.0-or-later
import asyncio
import json
import os
import pathlib
import socket
import sys
import tempfile
import threading
import unittest
from importlib.util import find_spec

from helper import FakeServer, ndjson, run, sse

import gi

gi.require_version("Pango", "1.0")
from ollama_chat import markdown, prompt, tools  # noqa: E402
from ollama_chat.devlog import DevLog  # noqa: E402
from ollama_chat.engine import Engine, ModelRegistry  # noqa: E402
from ollama_chat.mcp import McpManager  # noqa: E402
from ollama_chat.net import Http, NetError  # noqa: E402
from ollama_chat.providers import (  # noqa: E402
    ChatRequest,
    LMStudioProvider,
    OllamaProvider,
)
from ollama_chat.searxng import SearxngError, SearxngServer  # noqa: E402
from ollama_chat.store import Conversation, Message, Store  # noqa: E402


class FakeSettings:
    def __init__(self, **values):
        self.values = {
            "cloud-enabled": False,
            "ollama-enabled": True,
            "lmstudio-enabled": False,
            "system-prompt": "SYSTEM",
            "include-date": False,
            "memory-enabled": True,
            "memory-tools": True,
            "developer-mode": False,
            "disabled-tools": [],
            "search-provider": "ollama",
            "max-tool-rounds": 3,
            "context-length": 8192,
        } | {k.replace("_", "-"): v for k, v in values.items()}

    def get(self, key):
        return self.values[key]

    get_boolean = get_string = get_int = get_strv = get


class FakeKeys:
    def get(self, _provider):
        return ""


class FakeView:
    def __init__(self, allow=True):
        self.allow = allow
        self.asked = []

    def message_added(self, message):
        pass

    message_changed = message_added

    async def approve(self, tool, arguments):
        self.asked.append((tool.name, arguments))
        return self.allow


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def test_conversation_round_trip(self):
        conv = Conversation(title="50% off", options={"tools": True})
        self.store.save_conversation(conv)
        self.store.add_message(conv.id, Message("user", "hello", {"images": ["x"]}))
        conv.title = "50% discount"
        self.store.save_conversation(conv)  # must not drop the messages
        self.assertEqual(self.store.messages(conv.id)[0].data, {"images": ["x"]})
        self.assertEqual(self.store.conversations()[0], conv)
        self.assertEqual(len(self.store.conversations("50%")), 1)
        self.assertEqual(len(self.store.conversations("5_%")), 0)
        self.assertEqual(len(self.store.conversations("HELLO")), 1)

    def test_delete_and_restore(self):
        conv = self.store.save_conversation(Conversation(title="a"))
        for text in "one", "two":
            self.store.add_message(conv.id, Message("user", text))
        updated = conv.updated
        messages = self.store.delete_conversation(conv)
        self.assertEqual(self.store.conversations(), [])
        self.assertEqual(self.store.messages(conv.id), [])
        self.store.restore_conversation(conv, messages)
        self.assertEqual(self.store.messages(conv.id), messages)
        self.assertEqual(self.store.conversations()[0].updated, updated)

    def test_memories(self):
        self.assertTrue(self.store.add_memory(" likes\n tea "))
        self.assertFalse(self.store.add_memory("likes tea"))
        self.assertFalse(self.store.add_memory("  "))
        memory = self.store.memories()[0]
        self.assertEqual(memory.content, "likes tea")
        self.assertTrue(self.store.delete_memory(memory.id))
        self.assertFalse(self.store.delete_memory(memory.id))


class PromptTest(unittest.TestCase):
    def test_empty_prompt_sends_no_system_message(self):
        result = prompt.build_prompt([Message("user", "hi")])
        self.assertEqual(result.messages, [{"role": "user", "content": "hi"}])

    def test_order_of_parts(self):
        store = Store(":memory:")
        store.add_memory("likes tea")
        result = prompt.build_prompt(
            [Message("user", "hi")], "SYS", "PERS", store.memories(), True
        )
        text = result.messages[0]["content"]
        positions = [text.index(p) for p in ("SYS", "PERS", "Today", "[1] likes tea")]
        self.assertEqual(positions, sorted(positions))

    def test_memory_budget_prefers_relevant(self):
        store = Store(":memory:")
        store.add_memory("the cat is called Miso")
        for number in range(20):
            store.add_memory(f"unrelated fact number {number}")
        chosen = prompt.select_memories(store.memories(), "Where is my cat?", 100)
        self.assertIn("the cat is called Miso", [m.content for m in chosen])
        self.assertLessEqual(sum(len(m.content) for m in chosen), 100)

    def test_unanswered_tool_calls_get_a_result(self):
        call = {"id": "1", "name": "t", "arguments": {}}
        history = [
            Message("user", "a"),
            Message("assistant", "", {"tool_calls": [call]}),
            Message("assistant", "", {"error": "failed"}),
            Message("user", "b"),
        ]
        roles = [m["role"] for m in prompt.convert_history(history)]
        self.assertEqual(roles, ["user", "assistant", "tool", "user"])

    def test_reasoning_only_kept_in_current_turn(self):
        history = [
            Message("user", "a"),
            Message("assistant", "x", {"thinking": "old"}),
            Message("user", "b"),
            Message("assistant", "y", {"thinking": "new"}),
        ]
        result = prompt.convert_history(history)
        self.assertNotIn("thinking", result[1])
        self.assertEqual(result[3]["thinking"], "new")


class MarkdownTest(unittest.TestCase):
    def kinds(self, text):
        return [b.kind for b in markdown.parse(text)]

    def test_blocks(self):
        text = (
            "# Title\ntext\n\n- a\n  more\n  - b\n1. c\n\n> quote\n> - x\n\n---\n"
            "| a | b |\n|---|:-:|\n| 1 | `x|y` |\n\n```py\nif a < b:\n    pass\n```\nend"
        )
        self.assertEqual(
            self.kinds(text),
            "heading paragraph item item item quote rule table code paragraph".split(),
        )
        blocks = markdown.parse(text)
        self.assertEqual(blocks[2].text, "a\nmore")
        self.assertEqual(blocks[3].level, 1)
        self.assertEqual(blocks[7].rows, [["a", "b"], ["1", "<tt>x|y</tt>"]])
        self.assertEqual(blocks[8].text, "if a < b:\n    pass")

    def test_empty_table_cells(self):
        rows = markdown.parse("| a | b | c |\n|--|--|--|\n| 1 | | 3 |\n|| 2 | 3 |")[
            0
        ].rows
        self.assertEqual(rows[1:], [["1", "", "3"], ["", "2", "3"]])

    def test_unclosed_fence(self):
        self.assertEqual(self.kinds("```\na\n\nb"), ["code"])

    def test_inline(self):
        cases = {
            "**b** *i* `c*d*`": "<b>b</b> <i>i</i> <tt>c*d*</tt>",
            "snake_case_name 2 * 3 * 4": "snake_case_name 2 * 3 * 4",
            r"\*no\*": "*no*",
            "[x](javascript:alert)": "x",
            "a & <b>": "a &amp; &lt;b&gt;",
        }
        for source, expected in cases.items():
            self.assertEqual(markdown.inline(source), expected)

    def test_always_valid_markup(self):
        nasty = [
            "[a **b](http://x.y) c**",
            '[https://a.b](https://a.b?x=1&y="2")',
            "**_`<`_** *a **b* c**",
            "http://a.b/?q='x'&amp;",
            "![alt](https://a.b/i.png) ~~**x~~**",
            "***",
            "`` ` ``",
        ]
        for text in nasty:
            for size in range(len(text) + 1):
                markup = markdown.inline(text[:size])
                self.assertTrue(markdown.is_valid(markup), markup)
        link = markdown.inline("[a](https://b.c)")
        self.assertEqual(link.count("<a "), 1)


class ToolsTest(unittest.TestCase):
    def test_calculator(self):
        self.assertEqual(tools.calculate("sqrt(16) + 2^3 * -1"), "-4.0")
        for bad in ("__import__('os')", "9**9**9", "a", "1/0", "'a'*9", "(1).real"):
            with self.assertRaises(tools.ToolError, msg=bad):
                tools.calculate(bad)

    def test_files_and_commands(self):
        box = tools.ToolBox(None, Store(":memory:"), FakeSettings(), str, None)
        by_name = {t.name: t for t in box.builtin}
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "new", "a.txt")
            call = {"path": path, "content": "hi", "invented": 1}
            self.assertFalse(run(box.run(by_name["write_file"], call))[1])
            result = run(box.run(by_name["read_file"], {"path": path}))
            self.assertEqual(result, ("hi", False))
            _text, failed = run(box.run(by_name["read_file"], {"path": folder}))
            self.assertTrue(failed)
        text, failed = run(
            box.run(by_name["run_command"], {"command": "echo a; exit 3"})
        )
        self.assertEqual(text, "Exit status: 3\na\n")
        text, failed = run(box.run(by_name["run_command"], {}))
        self.assertTrue(failed and "missing" in text)
        self.assertTrue(all(t.sensitive for t in box.builtin[4:]))


class SearxngTest(unittest.TestCase):
    PATH = "/search?q=caf%C3%A9+%26+tea&format=json"

    def search(self, answer, address="{}", **arguments):
        server = FakeServer({self.PATH: answer})
        self.addCleanup(server.close)
        settings = FakeSettings(
            search_provider="searxng", searxng_url=address.format(server.url)
        )
        store = Store(":memory:")
        box = tools.ToolBox(Http("t"), store, settings, str, McpManager(store, "1"))

        async def scenario():
            available = await box.available()
            self.assertNotIn("web_fetch", available)  # there is no Ollama key
            return await box.run(
                available["web_search"], {"query": "café & tea"} | arguments
            )

        text, failed = run(scenario())
        self.assertNotIn("Authorization", server.requests[0][2])
        return text, failed

    def test_results(self):
        results = [
            {"title": f"T{n}", "url": f"http://x/{n}", "content": None}
            for n in range(9)
        ]
        answer = (200, json.dumps({"results": results}))
        for address in "{}", "{}/", "{}/search":
            text, failed = self.search(answer, address, max_results=2)
            self.assertFalse(failed)
            self.assertIn("T1\nhttp://x/1", text)
            self.assertNotIn("T2", text)

    def test_problems(self):
        empty = {"results": [], "unresponsive_engines": [["bing", "timeout"]]}
        for answer, expected in (
            ((403, "<html>"), "settings.yml"),
            ((429, "Too Many Requests"), "limiting"),
            ((200, "<html>"), "invalid response"),
            ((200, json.dumps(empty)), "bing: timeout"),
        ):
            text, failed = self.search(answer)
            self.assertTrue(failed)
            self.assertIn(expected, text)
        self.assertEqual(self.search((200, "{}")), ("No results.", False))


class SearxngServerTest(unittest.TestCase):
    FOLDER = pathlib.Path(__file__).resolve().parent.parent / "vendor"

    def server(self, folder):
        cache = tempfile.TemporaryDirectory()
        self.addCleanup(cache.cleanup)
        server = SearxngServer(Http("t"), str(folder), cache.name)
        self.addCleanup(server.stop)
        return server

    @unittest.skipUnless(
        find_spec("flask_babel") and find_spec("msgspec") and find_spec("whitenoise"),
        "the dependencies of SearXNG are not installed",
    )
    def test_start_and_restart(self):
        server = self.server(self.FOLDER)

        async def stopped(process):
            while process.get_identifier():
                await asyncio.sleep(0.05)

        async def scenario():
            first = asyncio.create_task(server.ensure())
            await asyncio.sleep(0)
            other = asyncio.create_task(server.ensure())
            await asyncio.sleep(0.1)
            first.cancel()  # stopping one reply must not break the other
            url = await other
            process = server._process
            config = await server.http.json("GET", f"{url}/config")
            self.assertGreater(sum(e["enabled"] for e in config["engines"]), 5)
            process.force_exit()  # a crash
            await stopped(process)
            await asyncio.sleep(0.05)
            self.assertEqual(server.url, "")
            await server.ensure()
            process = server._process
            server.stop()
            await stopped(process)

        run(scenario())

    def test_broken_server(self):
        with tempfile.TemporaryDirectory() as folder:
            package = pathlib.Path(folder, "searxng", "searx")
            package.mkdir(parents=True)
            (package / "__init__.py").touch()
            (package / "webapp.py").write_text("raise SystemExit('it broke')")
            with self.assertRaisesRegex(SearxngError, "it broke"):
                run(self.server(folder).ensure())


class McpTest(unittest.TestCase):
    def test_round_trip(self):
        store = Store(":memory:")
        script = pathlib.Path(__file__).with_name("fake_mcp.py")
        store.save_mcp_server("My Server", f"'{sys.executable}' '{script}'")
        store.save_mcp_server("Broken", "/does/not/exist")
        manager = McpManager(store, "1")

        async def check():
            found = await manager.tools()
            self.assertEqual([t.name for t in found], ["my_server__echo_text"])
            self.assertTrue(found[0].sensitive)
            box = tools.ToolBox(None, store, FakeSettings(), str, manager)
            self.assertEqual(await box.run(found[0], {"text": "x"}), ("echo: x", False))
            _text, failed = await box.run(found[0], {"text": "fail"})
            self.assertTrue(failed)
            text, _failed = await box.run(found[0], {"text": "data"})
            self.assertEqual(text, "guests.1.name: Ann\nguests.2.name: Bo\nopen: yes")
            text, _failed = await box.run(found[0], {"text": "file"})
            self.assertTrue(text.startswith('{"guests"'))  # not declared as data
            self.assertEqual(len(manager.errors), 1)
            manager.stop()

        run(check())


class ProviderTest(unittest.TestCase):
    def serve(self, routes):
        server = FakeServer(routes)
        self.addCleanup(server.close)
        return server

    async def collect(self, provider, request):
        return [e async for e in provider.stream(provider.build_body(request))]

    def test_ollama_stream(self):
        done = {"done": True, "eval_count": 10, "eval_duration": 1e9}
        server = self.serve(
            {
                "/api/chat": (
                    200,
                    ndjson(
                        {"message": {"thinking": "hm"}},
                        {"message": {"content": "hé"}},
                        done,
                    ),
                )
            }
        )
        provider = OllamaProvider(Http("t"), server.url + "/api/", "KEY", cloud=True)
        request = ChatRequest("m", [], options={"num_ctx": 1, "top_p": 0.5})
        events = run(self.collect(provider, request))
        self.assertEqual(events[:2], [("thinking", "hm"), ("content", "hé")])
        self.assertEqual(events[2][1]["tokens_per_second"], 10)
        _path, body, headers = server.requests[0]
        self.assertEqual(body["options"], {"top_p": 0.5})
        self.assertEqual(headers["Authorization"], "Bearer KEY")

    def test_errors(self):
        server = self.serve(
            {
                "/api/chat": [
                    (401, '{"error": "Unauthorized"}'),
                    (200, ndjson({"message": {"content": "a"}})),
                    (200, ndjson({"error": "out of memory"})),
                ]
            }
        )
        provider = OllamaProvider(Http("t"), server.url)
        for expected in ("Unauthorized", "closed", "out of memory"):
            with self.assertRaisesRegex(NetError, expected):
                run(self.collect(provider, ChatRequest("m", [])))
        with self.assertRaises(NetError):
            run(OllamaProvider(Http("t"), "http://127.0.0.1:1").list_models())
        with self.assertRaises(NetError):
            run(OllamaProvider(Http("t"), "http://[bad").list_models())

    def test_lmstudio(self):
        def delta(finish=None, **values):
            return {"choices": [{"delta": values, "finish_reason": finish}]}

        server = self.serve(
            {
                "/api/v0/models": (
                    200,
                    json.dumps(
                        {
                            "data": [
                                {"id": "e", "type": "embeddings"},
                                {
                                    "id": "v",
                                    "type": "vlm",
                                    "capabilities": ["tool_use"],
                                    "max_context_length": 9,
                                },
                            ]
                        }
                    ),
                ),
                "/v1/chat/completions": (
                    200,
                    sse(
                        delta(reasoning_content="hm"),
                        delta(content="hi"),
                        delta(finish="stop"),
                        {"choices": [], "usage": {"completion_tokens": 5}},
                    ),
                ),
            }
        )
        provider = LMStudioProvider(Http("t"), server.url + "/v1")
        models = run(provider.list_models())
        self.assertEqual([m.name for m in models], ["v"])
        self.assertEqual(models[0].capabilities, {"completion", "tools", "vision"})
        messages = [{"role": "user", "content": "x", "images": ["/9j/abc"]}]
        events = run(self.collect(provider, ChatRequest("v", messages)))
        self.assertEqual([k for k, _v in events], ["thinking", "content", "stats"])
        sent = server.requests[1][1]["messages"]
        self.assertTrue(
            sent[0]["content"][1]["image_url"]["url"].startswith("data:image/jpeg")
        )


class CancelTest(unittest.TestCase):
    def test_cancel_closes_the_connection(self):
        closed = threading.Event()
        listener = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(listener.close)

        def serve():
            connection, _address = listener.accept()
            connection.recv(65536)
            connection.sendall(b"HTTP/1.1 200 OK\r\n\r\nfirst\n")
            connection.settimeout(10)
            try:
                while connection.recv(65536):  # the request may arrive in pieces
                    pass
            except ConnectionResetError:
                pass  # closed with unread data, which is just as good
            closed.set()
            connection.close()

        threading.Thread(target=serve, daemon=True).start()

        async def scenario():
            lines = []

            async def read():
                url = f"http://127.0.0.1:{listener.getsockname()[1]}/"
                async for line in Http("t").lines(url, {}):
                    lines.append(line)

            task = asyncio.ensure_future(read())
            while not lines:
                await asyncio.sleep(0.01)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            while not closed.is_set():
                await asyncio.sleep(0.01)

        run(scenario())

    def test_cancel_stops_commands(self):
        async def scenario():
            with tempfile.TemporaryDirectory() as folder:
                marker = os.path.join(folder, "marker")
                task = asyncio.ensure_future(
                    tools._run_command(f"sleep 1; touch '{marker}'")
                )
                await asyncio.sleep(0.3)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                await asyncio.sleep(1.2)
                self.assertFalse(os.path.exists(marker))

        run(scenario())


class EngineTest(unittest.TestCase):
    def test_tool_loop(self):
        call = "Let me see.\n\n@call run_command\ncommand: echo hey\n@end"
        end = {"done": True}
        for allow in True, False:
            server = FakeServer(
                {
                    "/api/tags": (200, '{"models": [{"name": "m"}]}'),
                    "/api/show": (
                        200,
                        '{"capabilities": ["tools"], '
                        '"model_info": {"x.context_length": 4096}}',
                    ),
                    "/api/chat": [
                        (200, ndjson({"message": {"content": call}}, end)),
                        (200, ndjson({"message": {"content": "done"}}, end)),
                    ],
                }
            )
            self.addCleanup(server.close)
            store, http = Store(":memory:"), Http("t")
            settings = FakeSettings(ollama_url=server.url)
            registry = ModelRegistry(http, settings, FakeKeys())
            box = tools.ToolBox(http, store, settings, str, McpManager(store, "1"))
            log = DevLog()
            engine = Engine(store, settings, registry, box, log)
            conv = store.save_conversation(
                Conversation(provider="ollama", model="m", options={"tools": True})
            )
            history = [store.add_message(conv.id, Message("user", "go"))]
            view = FakeView(allow)

            async def scenario(registry=registry, engine=engine):
                await registry.refresh()
                await engine.run(conv, history, view)  # noqa: B023

            run(scenario())
            self.assertEqual(view.asked, [("run_command", {"command": "echo hey"})])
            self.assertEqual(
                [m.role for m in history], ["user", "assistant", "tool", "assistant"]
            )
            self.assertEqual("hey" in history[2].content, allow)
            self.assertEqual(history[3].content, "done")
            self.assertEqual(store.messages(conv.id), history)
            body = [r[1] for r in server.requests if r[0] == "/api/chat"][1]
            self.assertEqual(body["options"]["num_ctx"], 4096)
            self.assertEqual(
                [m["role"] for m in body["messages"]],
                ["system", "user", "assistant", "user"],
            )
            self.assertNotIn("tools", body)
            system, _user, sent_call, result = (m["content"] for m in body["messages"])
            self.assertEqual(sent_call, call)
            self.assertRegex(result, r"^@result run_command #\w+\n")
            self.assertIn("@call save_memory", system)
            self.assertNotIn("@call web_search", system)  # there is no API key
            self.assertEqual(log.records.get_n_items(), 2)

    def reply(self, *answers, limit=2):
        """Run one turn against canned answers; return (history, request bodies)."""
        end = {"done": True}
        server = FakeServer(
            {
                "/api/tags": (
                    200,
                    '{"models": [{"name": "m", "capabilities": ["completion", "tools"]}]}',
                ),
                "/api/show": (200, '{"capabilities": ["tools"]}'),
                "/api/chat": [(200, ndjson({"message": a}, end)) for a in answers],
            }
        )
        self.addCleanup(server.close)
        store, http = Store(":memory:"), Http("t")
        settings = FakeSettings(ollama_url=server.url, max_tool_rounds=limit)
        registry = ModelRegistry(http, settings, FakeKeys())
        box = tools.ToolBox(http, store, settings, str, McpManager(store, "1"))
        engine = Engine(store, settings, registry, box, DevLog())
        conv = store.save_conversation(
            Conversation(provider="ollama", model="m", options={"tools": True})
        )
        history = [store.add_message(conv.id, Message("user", "go"))]

        async def scenario():
            await registry.refresh()
            await engine.run(conv, history, FakeView())

        run(scenario())
        self.assertEqual(store.messages(conv.id), history)
        return history, [r[1] for r in server.requests if r[0] == "/api/chat"]

    CALL = {"content": "@call get_current_time\n@end\n"}

    def test_answers_after_the_last_step(self):
        history, bodies = self.reply(self.CALL, self.CALL, {"content": "answer"})
        self.assertEqual(history[-1].content, "answer")
        self.assertEqual(len({b["messages"][0]["content"] for b in bodies}), 1)
        self.assertIn("no tool calls left", bodies[2]["messages"][-1]["content"])
        self.assertNotIn("no tool calls left", json.dumps(bodies[1]))

    def test_tool_call_after_the_last_step_is_retried(self):
        stray = {"content": "Let me look once more.\n\n" + self.CALL["content"]}
        history, bodies = self.reply(self.CALL, self.CALL, stray, {"content": "answer"})
        self.assertEqual(
            [m.role for m in history],
            ["user", "assistant", "tool", "assistant", "tool", "assistant"],
        )
        self.assertEqual(history[-1].content, "answer")
        self.assertEqual(len(bodies), 4)
        self.assertNotIn("refused_call", history[-1].data)

    def test_mistakes_go_back_to_the_model(self):
        wrong = {"content": "@call get_current_time\nnow\n@end"}
        history, bodies = self.reply(wrong, {"content": "answer"})
        self.assertIn("parameter: value", history[2].content)
        self.assertTrue(history[2].data["is_error"])
        self.assertEqual(bodies[1]["messages"][2]["content"], wrong["content"])
        self.assertEqual(history[-1].content, "answer")

    def test_builtin_calls_are_explained(self):
        native = {"function": {"name": "tool.get_current_time", "arguments": {}}}
        history, bodies = self.reply({"tool_calls": [native]}, {"content": "answer"})
        self.assertIn("as text", history[2].content)
        self.assertIn("built-in", bodies[1]["messages"][2]["content"])
        self.assertEqual(history[-1].content, "answer")

    def test_empty_reply_is_retried(self):
        history, bodies = self.reply({"thinking": "hm"}, {"content": "answer"})
        self.assertEqual(history[-1].content, "answer")
        self.assertEqual(len(bodies), 2)

    def test_gives_up_visibly(self):
        for stubborn in self.CALL, {"content": " "}:
            history, bodies = self.reply(self.CALL, stubborn, stubborn, limit=1)
            self.assertTrue(history[-1].data["unanswered"])
            self.assertNotIn("tool_calls", history[-1].data)
            self.assertEqual(len(bodies), 3)


if __name__ == "__main__":
    unittest.main()
