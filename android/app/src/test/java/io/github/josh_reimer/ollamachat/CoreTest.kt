// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat

import com.sun.net.httpserver.HttpServer
import io.github.josh_reimer.ollamachat.core.*
import java.net.InetSocketAddress
import java.util.concurrent.Executors
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

private class FakeStore : Store {
    val saved = LinkedHashMap<Long, Message>()
    val facts = mutableListOf<Memory>()
    override fun conversations(query: String) = emptyList<Conversation>()
    override fun saveConversation(conv: Conversation) = conv
    override fun deleteConversation(id: String) = Unit
    override fun messages(conversationId: String) = saved.values.toList()
    override fun addMessage(conversationId: String, message: Message) =
        message.copy(id = saved.size + 1L).also { saved[it.id] = it }
    override fun updateMessage(message: Message) { saved[message.id] = message }
    override fun truncate(conversationId: String, messageId: Long) = Unit
    override fun memories() = facts.toList()
    override fun addMemory(content: String) = facts.add(Memory(facts.size + 1L, content))
    override fun deleteMemory(id: Long) = facts.removeIf { it.id == id }
    override fun personalities() = emptyList<Personality>()
    override fun savePersonality(personality: Personality) = Unit
    override fun deletePersonality(id: String) = Unit
}

private object NoView : ChatView {
    override fun messageAdded(message: Message) = Unit
    override fun messageChanged(message: Message) = Unit
}

class CoreTest {
    private val requests = mutableListOf<Pair<String, JSONObject>>()
    private var server: HttpServer? = null

    @After
    fun stop() {
        server?.stop(0)
    }

    /** Answers each path with its replies in turn. */
    private fun serve(vararg routes: Pair<String, List<String>>, status: Int = 200): String {
        val left = routes.associate { (path, replies) -> path to replies.toMutableList() }
        server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0).apply {
            executor = Executors.newCachedThreadPool()
            createContext("/") { exchange ->
                val path = exchange.requestURI.toString()
                val body = exchange.requestBody.readBytes().decodeToString()
                synchronized(requests) { requests += path to JSONObject(body.ifEmpty { "{}" }) }
                val replies = left[exchange.requestURI.path]
                val reply = if (replies == null) "{}" else if (replies.size > 1) replies.removeAt(0) else replies.first()
                exchange.sendResponseHeaders(if (replies == null) 404 else status, 0)
                exchange.responseBody.use { it.write(reply.toByteArray()) }
            }
            start()
        }
        return "http://127.0.0.1:${server!!.address.port}"
    }

    private fun chunk(text: String) = JSONObject().put("message", JSONObject().put("content", text)).toString() + "\n{\"done\": true}\n"

    private fun reply(vararg answers: String, limit: Int = 2): Pair<List<Message>, List<List<JSONObject>>> {
        val url = serve(
            "/api/tags" to listOf("""{"models": [{"name": "m", "capabilities": ["completion", "tools"]}]}"""),
            "/api/show" to listOf("""{"capabilities": ["tools"], "model_info": {"x.context_length": 4096}}"""),
            "/api/chat" to answers.toList(),
        )
        val config = { Config(ollamaEnabled = true, ollamaUrl = url, maxToolRounds = limit) }
        val store = FakeStore()
        val registry = ModelRegistry(Http(), config)
        val engine = Engine(store, config, registry, ToolBox(Http(), store, config))
        runBlocking {
            registry.refresh()
            val conv = Conversation("c", provider = "ollama", model = "m", tools = true)
            engine.run(conv, listOf(store.addMessage("c", Message("user", "go"))), NoView)
        }
        val bodies = requests.filter { it.first == "/api/chat" }.map { it.second }
        bodies.forEach { assertEquals(4096, it.getJSONObject("options").getInt("num_ctx")) }
        return store.saved.values.toList() to bodies.map { it.getJSONArray("messages").objects() }
    }

    private val call = "@call calculate\nexpression: 6 * 7\n@end\n"

    @Test
    fun toolLoop() {
        val (history, bodies) = reply(chunk("Let me see.\n\n$call"), chunk("done"))
        assertEquals(listOf("user", "assistant", "tool", "assistant"), history.map { it.role })
        assertEquals("42", history[2].content)
        assertEquals("done", history[3].content)
        assertEquals(listOf("system", "user", "assistant", "user"), bodies[1].map { it.getString("role") })
        val system = bodies[1][0].getString("content")
        assertTrue("@call save_memory" in system)
        assertFalse("@call web_search" in system) // there is no API key
        assertEquals("Let me see.\n\n${call.trim()}", bodies[1][2].getString("content"))
        assertTrue(Regex("@result calculate #(\\w+)\n42\n@end #\\1").matches(bodies[1][3].getString("content")))
    }

    @Test
    fun answersAfterTheLastStep() {
        val (history, bodies) = reply(chunk(call), chunk(call), chunk("answer"))
        assertEquals("answer", history.last().content)
        assertEquals(1, bodies.map { it[0].getString("content") }.toSet().size)
        assertTrue("no tool calls left" in bodies[2].last().getString("content"))
        assertFalse("no tool calls left" in bodies[1].last().getString("content"))
    }

    @Test
    fun strayCallAfterTheLastStepIsRetried() {
        val (history, bodies) = reply(chunk(call), chunk(call), chunk("Once more.\n$call"), chunk("answer"))
        assertEquals(6, history.size)
        assertEquals("answer", history.last().content)
        assertEquals(4, bodies.size)
        assertFalse(history.last().refusedCall)
    }

    @Test
    fun mistakesAndBuiltinCallsGoBackToTheModel() {
        val builtin = """{"message": {"tool_calls": [{"function": {"name": "x.calculate"}}]}}""" + "\n{\"done\": true}"
        val (history, _) = reply(chunk("@call calculate\nnow\n@end"), builtin, chunk("answer"), limit = 5)
        assertTrue("parameter: value" in history[2].content && history[2].isError)
        assertTrue("built-in function calls do not work" in history[4].content)
        assertEquals("calculate", history[4].toolName)
    }

    @Test
    fun brokenStreamIsReported() {
        val (history, _) = reply("{\"message\": {\"content\": \"half\"}}\n")
        assertEquals("half", history.last().content)
        assertTrue("before the reply was complete" in history.last().error)
    }

    @Test
    fun openAiStream() {
        val url = serve(
            "/v1/models" to listOf("""{"data": [{"id": "gpt"}, {"id": "text-embed"}]}"""),
            "/v1/chat/completions" to listOf(
                "data: {\"choices\": [{\"delta\": {\"reasoning\": \"hm\", \"content\": null}}]}\n\n" +
                    "data: {\"choices\": [{\"delta\": {\"content\": \"hé\"}, \"finish_reason\": null}]}\n\n" +
                    "data: {\"choices\": [{\"delta\": {}, \"finish_reason\": \"stop\"}]}\n\ndata: [DONE]\n\n",
            ),
        )
        runBlocking {
            val provider = LMStudioProvider(Http(), "$url/v1")
            assertEquals(listOf("gpt"), provider.listModels().map { it.name })
            val events = mutableListOf<Event>()
            provider.stream(provider.buildBody(ChatRequest("gpt", emptyList()))).collect { events += it }
            assertEquals(listOf(Event.Thinking("hm"), Event.Content("hé"), Event.End), events)
        }
    }

    @Test
    fun errorsAreExplained() {
        val url = serve("/api/tags" to listOf("""{"error": "bad key"}"""), status = 401)
        runBlocking {
            val registry = ModelRegistry(Http()) { Config(ollamaEnabled = true, ollamaUrl = url, lmEnabled = true, lmUrl = "127.0.0.1:1") }
            registry.refresh()
            assertTrue("rejected the API key" in registry.errors[0])
            assertTrue("Could not reach LM Studio" in registry.errors[1])
            assertThrows(NetError::class.java) { runBlocking { Http().json("not a url") } }
        }
    }

    @Test
    fun cancellingDropsTheConnection() {
        val hanging = java.net.ServerSocket(0)
        try {
            runBlocking {
                val job = launch { Http().lines("http://127.0.0.1:${hanging.localPort}/").collect {} }
                val socket = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { hanging.accept() }
                delay(100)
                job.cancel()
                kotlinx.coroutines.withTimeout(3000) { job.join() }
                socket.soTimeout = 3000
                val input = socket.getInputStream()
                while (input.read() >= 0) Unit // ends when the client closes
            }
        } finally {
            hanging.close()
        }
    }

    @Test
    fun calculator() {
        for ((expression, expected) in listOf(
            "0.1 + 0.2" to "0.3", "-2 ** 2" to "-4", "2 ** 3 ** 2" to "512", "2 ** -1" to "0.5", "-7 // 2" to "-4",
            "-7 % 3" to "2", "7 % -3" to "-2", "2^10" to "1024", "sqrt(16) + max(1, 2, 3)" to "7", "round(2.5)" to "2",
            "1e3 / 8" to "125", "2 ** 100" to "1267650600228229401496703205376", "(1 + 2) * -3" to "-9", "5 - 5" to "0",
        )) assertEquals(expression, expected, Calculator.calculate(expression))
        for (wrong in listOf("", "1 +", "1 / 0", "open(1)", "1 2", "9 ** 9999", "1e999999999", "sqrt(-1)", "(((", "x", "sqrt()")) {
            assertThrows(wrong, ToolError::class.java) { Calculator.calculate(wrong) }
        }
    }

    @Test
    fun promptParts() {
        val memories = listOf(Memory(2, "Likes tea"), Memory(1, "Is called Ann"))
        val system = buildPrompt(listOf(Message("user", "hi")), "Base", "Short", memories, java.time.LocalDate.of(2026, 12, 28))[0].content
        assertEquals(
            listOf("Base", "# Personality\nShort", "Today's date is Monday, 2026-12-28."), system.split("\n\n").take(3),
        )
        assertTrue(system.endsWith("- [1] Is called Ann\n- [2] Likes tea"))
        assertEquals(listOf(1L), selectMemories(listOf(Memory(2, "x".repeat(20)), Memory(1, "likes green tea")), "green", 20).map { it.id })
    }

    @Test
    fun unansweredCallsAreCancelled() {
        val calls = listOf(ToolCall("call_a", "t"), ToolCall("call_b", "t"))
        val sent = convertHistory(
            listOf(
                Message("user", "go"), Message("assistant", toolCalls = calls), Message("tool", "fine", toolName = "t", toolCallId = "call_a"),
                Message("user", "next"),
            )
        )
        assertEquals(listOf("user", "assistant", "user", "user"), sent.map { it.role })
        assertTrue("Cancelled by the user." in sent[2].content && "fine" in sent[2].content)
    }

    @Test
    fun markdown() {
        val blocks = parseMarkdown("# Hi\nOne\ntwo\n\n- a\n  more\n  1. b\n\n> q\n\n| A | B |\n|---|---|\n| 1 | 2 |\n---\n```py\nx = 1\n")
        assertEquals(
            listOf(
                Block.Heading(1, "Hi"), Block.Paragraph("One\ntwo"), Block.Item(0, "•", "a\nmore"), Block.Item(1, "1.", "b"),
                Block.Quote("q"), Block.Table(listOf(listOf("A", "B"), listOf("1", "2"))), Block.Rule, Block.Code("py", "x = 1\n".trim()),
            ),
            blocks,
        )
        assertEquals(
            listOf(Span("a "), Span("b ", setOf(Style.BOLD)), Span("c", setOf(Style.BOLD, Style.ITALIC)), Span(" 2 * 3 snake_case_x "),
                Span("**x**", setOf(Style.CODE)), Span(" "), Span("l", link = "http://x.y"), Span(" "), Span("*")),
            parseInline("a **b *c*** 2 * 3 snake_case_x `**x**` [l](http://x.y) \\*"),
        )
    }
}
