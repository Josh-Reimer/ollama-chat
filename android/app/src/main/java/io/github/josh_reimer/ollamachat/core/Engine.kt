// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

import java.time.LocalDate
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.transformWhile

private const val TITLE_PROMPT =
    "Write a title of at most six words for the conversation below. Reply with the title " +
        "only, in the language of the conversation, without quotes.\n\n"

private const val ANSWER_NOW =
    "[Automatic note from the chat app, not written by the user] You have no tool calls left " +
        "for this reply. Do not call or ask for tools. Answer the user's last message now, " +
        "using what you have found so far, and say briefly what you could not find out."

/** Shows messages while they are written. Messages are matched by id. */
interface ChatView {
    fun messageAdded(message: Message)
    fun messageChanged(message: Message)
}

/** Enabled providers and the models they offer. */
class ModelRegistry(private val http: Http, private val config: () -> Config) {
    var providers: Map<String, Provider> = emptyMap()
        private set
    var models: List<Model> = emptyList()
        private set
    var errors: List<String> = emptyList()
        private set

    suspend fun refresh() {
        val settings = config()
        val found = buildList {
            if (settings.cloudEnabled && settings.cloudKey.isNotEmpty()) {
                add(OllamaProvider(http, CLOUD_URL, settings.cloudKey, cloud = true))
            }
            if (settings.ollamaEnabled && settings.ollamaUrl.isNotBlank()) add(OllamaProvider(http, settings.ollamaUrl))
            if (settings.lmEnabled && settings.lmUrl.isNotBlank()) add(LMStudioProvider(http, settings.lmUrl, settings.lmKey))
        }
        val results = coroutineScope {
            found.map { provider ->
                async {
                    try {
                        provider.listModels() to null
                    } catch (error: NetError) {
                        emptyList<Model>() to provider.explain(error)
                    }
                }
            }.awaitAll()
        }
        providers = found.associateBy { it.id }
        models = results.flatMap { it.first }
        errors = results.mapNotNull { it.second }
    }

    fun find(provider: String, name: String) = models.firstOrNull { it.provider == provider && it.name == name }

    suspend fun described(provider: String, name: String): Pair<Provider, Model> {
        val source = providers[provider]
        val model = find(provider, name)
        if (source == null || model == null) throw NetError("${name.ifEmpty { "The model" }} is not available", 404)
        val full = source.describe(model)
        models = models.map { if (it == model) full else it }
        return source to full
    }
}

/** Runs a conversation turn: prompt, streaming, tools, repeat. */
class Engine(
    private val store: Store,
    private val config: () -> Config,
    private val registry: ModelRegistry,
    private val toolbox: ToolBox,
) {
    private class Prepared(val provider: Provider, val request: ChatRequest, val tools: Map<String, Tool>)

    private suspend fun prepare(conv: Conversation, history: List<Message>, answerNow: Boolean): Prepared {
        val (provider, model) = registry.described(conv.provider, conv.model)
        val settings = config()
        // Calls are plain text, so any model can try. Models that were never trained to use
        // tools are only bothered with them when the user asks for it.
        val tools = if (!conv.tools && !model.supports("tools")) emptyMap()
        else toolbox.available(conv.tools, settings.memoryEnabled && settings.memoryTools)
        val personality = (builtinPersonalities + store.personalities()).firstOrNull { it.id == conv.personality }
        var messages = buildPrompt(
            history,
            conv.systemPrompt ?: settings.systemPrompt,
            personality?.prompt.orEmpty(),
            if (settings.memoryEnabled) store.memories() else emptyList(),
            if (settings.includeDate) LocalDate.now() else null,
            if (tools.isEmpty()) "" else Alf.describeTools(tools.values),
        )
        // The tool list stays, as changing the start of the prompt would make a local
        // server read everything again.
        if (answerNow) messages = messages + ChatMessage("user", ANSWER_NOW)
        val think: Any? = when (conv.think) {
            null -> null
            "on" -> true
            "off" -> false
            else -> conv.think
        }
        val canThink = model.supports("thinking") || think is String && provider.id == "lmstudio"
        val request = ChatRequest(conv.model, messages, think.takeIf { canThink }, conv.temperature, contextLength(model))
        return Prepared(provider, request, tools)
    }

    private fun contextLength(model: Model): Int {
        val wanted = config().contextLength
        return if (model.contextLength > 0) minOf(wanted, model.contextLength) else wanted
    }

    /** Answer the last message of [start]. */
    suspend fun run(conv: Conversation, start: List<Message>, view: ChatView) {
        val history = start.toMutableList()
        var rounds = 0
        while (true) {
            val writer = Writer(store.addMessage(conv.id, Message("assistant")), view)
            view.messageAdded(writer.message)
            var tools = emptyMap<String, Tool>()
            try {
                tools = generate(conv, history, writer, rounds >= config().maxToolRounds)
                if (!writer.complete) {
                    // An empty reply, or a request for tools after the last step.
                    writer.message = Message("assistant", id = writer.message.id)
                    generate(conv, history, writer, answerNow = true)
                    if (!writer.complete) writer.message = writer.message.copy(unanswered = true)
                }
            } catch (error: NetError) {
                val text = registry.providers[conv.provider]?.explain(error) ?: error.message.orEmpty()
                writer.message = writer.message.copy(error = text)
                return
            } catch (error: CancellationException) {
                writer.message = writer.message.copy(stopped = true)
                throw error
            } finally {
                store.updateMessage(writer.message)
                view.messageChanged(writer.message)
            }
            history += writer.message
            if (writer.message.toolCalls.isEmpty()) return
            for (call in writer.message.toolCalls) {
                val tool = tools[call.name]
                val (text, failed) = when {
                    call.error != null -> "Error: ${call.error}" to true
                    tool == null -> "Error: there is no tool named ${call.name}" to true
                    else -> toolbox.run(tool, call.arguments)
                }
                val result = store.addMessage(
                    conv.id, Message("tool", text, toolName = call.name, toolCallId = call.id, isError = failed),
                )
                history += result
                view.messageAdded(result)
            }
            rounds++
        }
    }

    /** Collects a reply, and limits how often it is drawn and saved. */
    private inner class Writer(var message: Message, private val view: ChatView) {
        private var drawn = 0L
        private var saved = System.nanoTime()

        val complete get() = !message.refusedCall && (message.content.isNotBlank() || message.toolCalls.isNotEmpty())

        fun update(change: Message) {
            message = change
            val now = System.nanoTime()
            if (now - drawn > 50_000_000) {
                drawn = now
                view.messageChanged(message)
            }
            if (now - saved > 1_000_000_000) { // lose little if the app is killed
                saved = now
                store.updateMessage(message)
            }
        }
    }

    private suspend fun generate(
        conv: Conversation, history: List<Message>, writer: Writer, answerNow: Boolean,
    ): Map<String, Tool> {
        val prepared = prepare(conv, history, answerNow)
        val content = StringBuilder()
        val thinking = StringBuilder()
        val events = prepared.provider.stream(prepared.provider.buildBody(prepared.request))
        (if (prepared.tools.isEmpty()) events else findCalls(events, Alf.Parser(prepared.tools))).collect { event ->
            val message = writer.message
            when (event) {
                is Event.Content -> writer.update(message.copy(content = content.append(event.text).toString()))
                is Event.Thinking -> writer.update(message.copy(thinking = thinking.append(event.text).toString()))
                is Event.Call -> writer.update(
                    if (answerNow) message.copy(refusedCall = true)
                    else message.copy(toolCalls = message.toolCalls + event.call)
                )
                is Event.BuiltinCall, Event.End -> Unit
            }
        }
        return prepared.tools
    }

    private fun findCalls(events: Flow<Event>, parser: Alf.Parser): Flow<Event> = events.transformWhile { event ->
        when (event) {
            is Event.Content -> parser.feed(event.text).forEach { emit(it) }
            is Event.BuiltinCall -> emit(Event.Call(Alf.refuseBuiltinCall(event.name)))
            Event.End -> parser.finish().forEach { emit(it) }
            else -> emit(event)
        }
        !parser.done
    }

    /** Ask the model to name the conversation. Returns null on failure. */
    suspend fun makeTitle(conv: Conversation, history: List<Message>): String? {
        val text = history.filter { it.role in setOf("user", "assistant") && it.content.isNotEmpty() }
            .joinToString("\n\n") { "${it.role}: ${it.content.take(1000)}" }
        val reply = StringBuilder()
        try {
            val (provider, model) = registry.described(conv.provider, conv.model)
            val request = ChatRequest(
                conv.model,
                listOf(ChatMessage("user", TITLE_PROMPT + text.take(4000))),
                think = if (model.supports("thinking")) false else null,
                // The same context size, or a local server would reload the model.
                contextLength = contextLength(model),
            )
            provider.stream(provider.buildBody(request)).collect { if (it is Event.Content) reply.append(it.text) }
        } catch (_: NetError) {
            return null
        }
        return reply.trim().lines().last().trim(*" \"'*#“”.".toCharArray()).take(80).ifEmpty { null }
    }
}
