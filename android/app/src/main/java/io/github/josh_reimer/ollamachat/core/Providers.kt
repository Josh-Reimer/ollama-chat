// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.flow
import kotlinx.coroutines.flow.takeWhile
import org.json.JSONArray
import org.json.JSONException
import org.json.JSONObject

const val CLOUD_URL = "https://ollama.com"

/** Something that arrives while a model writes its reply. */
sealed interface Event {
    data class Content(val text: String) : Event
    data class Thinking(val text: String) : Event
    data class BuiltinCall(val name: String) : Event
    data class Call(val call: ToolCall) : Event
    data object End : Event
}

data class Model(
    val provider: String,
    val name: String,
    val capabilities: Set<String>? = null, // null: unknown
    val contextLength: Int = 0,
    val detail: String = "",
) {
    /** Unknown capabilities count as unsupported, as guessing causes errors. */
    fun supports(capability: String) = capabilities?.contains(capability) == true
}

data class ChatRequest(
    val model: String,
    val messages: List<ChatMessage>,
    val think: Any? = null, // null, Boolean, or "low", "medium" or "high"
    val temperature: Double? = null,
    val contextLength: Int? = null,
)

fun cleanUrl(url: String): String {
    var clean = url.trim().trimEnd('/')
    for (suffix in listOf("/api", "/v1")) clean = clean.removeSuffix(suffix)
    return if (clean.isNotEmpty() && "://" !in clean) "http://$clean" else clean
}

fun JSONArray?.objects(): List<JSONObject> = this?.let { a -> (0 until a.length()).mapNotNull(a::optJSONObject) }.orEmpty()
fun JSONArray?.strings(): List<String> = this?.let { a -> (0 until a.length()).map(a::optString) }.orEmpty()

/** Unlike optString, treats JSON null as missing. */
fun JSONObject.text(key: String): String = if (isNull(key)) "" else optString(key)

private fun parse(line: String) = try {
    JSONObject(line)
} catch (_: JSONException) {
    throw NetError("The server sent an invalid response", 500)
}

private fun interrupted() = NetError("The connection closed before the reply was complete", 500)

abstract class Provider(val id: String, val name: String, address: String, val key: String, protected val http: Http) {
    val url = cleanUrl(address)

    abstract suspend fun listModels(): List<Model>

    /** Fill in capabilities that the model list did not include. */
    abstract suspend fun describe(model: Model): Model
    abstract fun buildBody(request: ChatRequest): JSONObject
    abstract fun stream(body: JSONObject): Flow<Event>

    /** Turn a transport error into something actionable. */
    fun explain(error: NetError): String = when (error.status) {
        401, 403 -> "$name rejected the API key. Check it in Settings."
        0 -> "Could not reach $name at $url: ${error.message}"
        else -> "$name: ${error.message}"
    }
}

class OllamaProvider(http: Http, url: String, key: String = "", private val cloud: Boolean = false) :
    Provider(if (cloud) "ollama-cloud" else "ollama", if (cloud) "Ollama Cloud" else "Ollama", url, key, http) {

    override suspend fun listModels(): List<Model> =
        http.json("$url/api/tags", key = key).optJSONArray("models").objects().mapNotNull { item ->
            val capabilities = item.optJSONArray("capabilities").strings().toSet()
            if (capabilities.isNotEmpty() && "completion" !in capabilities) return@mapNotNull null // embedding model
            val details = item.optJSONObject("details") ?: JSONObject()
            Model(
                id, item.text("name"), capabilities.ifEmpty { null },
                detail = listOf(if (cloud) "" else details.text("parameter_size"), details.text("quantization_level"))
                    .filter { it.isNotEmpty() }.joinToString(" · "),
            )
        }.sortedBy { it.name }

    override suspend fun describe(model: Model): Model {
        if (model.capabilities != null && model.contextLength > 0) return model
        val data = http.json("$url/api/show", JSONObject().put("model", model.name), key)
        val info = data.optJSONObject("model_info") ?: JSONObject()
        val length = info.keys().asSequence().firstOrNull { it.endsWith(".context_length") }
        return model.copy(
            capabilities = data.optJSONArray("capabilities").strings().toSet(),
            contextLength = length?.let(info::optInt) ?: 0,
        )
    }

    override fun buildBody(request: ChatRequest): JSONObject {
        val messages = JSONArray()
        for (message in request.messages) {
            val entry = JSONObject().put("role", message.role).put("content", message.content)
            if (message.images.isNotEmpty()) entry.put("images", JSONArray(message.images))
            if (message.thinking.isNotEmpty()) entry.put("thinking", message.thinking)
            messages.put(entry)
        }
        val options = JSONObject()
        request.temperature?.let { options.put("temperature", it) }
        // Cloud models always use their full context.
        if (!cloud) request.contextLength?.let { options.put("num_ctx", it) }
        val body = JSONObject().put("model", request.model).put("messages", messages).put("stream", true)
        request.think?.let { body.put("think", it) }
        if (options.length() > 0) body.put("options", options)
        return body
    }

    override fun stream(body: JSONObject): Flow<Event> = flow {
        var finished = false
        http.lines("$url/api/chat", body, key).collect { line ->
            if (line.isBlank()) return@collect
            val data = parse(line)
            data.text("error").let { if (it.isNotEmpty()) throw NetError(it, 500) }
            val message = data.optJSONObject("message") ?: JSONObject()
            message.text("thinking").let { if (it.isNotEmpty()) emit(Event.Thinking(it)) }
            message.text("content").let { if (it.isNotEmpty()) emit(Event.Content(it)) }
            for (call in message.optJSONArray("tool_calls").objects()) {
                emit(Event.BuiltinCall(call.optJSONObject("function")?.text("name").orEmpty()))
            }
            if (data.optBoolean("done")) {
                finished = true
                emit(Event.End)
            }
        }
        if (!finished) throw interrupted()
    }
}

/** LM Studio, or any other server with an OpenAI-compatible API. */
class LMStudioProvider(http: Http, url: String, key: String = "") :
    Provider("lmstudio", "LM Studio", url, key, http) {

    override suspend fun listModels(): List<Model> {
        val items = try {
            // The native API reports capabilities; the compatible one does not.
            http.json("$url/api/v0/models", key = key).optJSONArray("data") ?: throw NetError("", 404)
        } catch (error: NetError) {
            if (error.status == 0) throw error
            http.json("$url/v1/models", key = key).optJSONArray("data")
        }
        return items.objects().mapNotNull { item ->
            val kind = item.text("type")
            val name = item.text("id")
            if ("embed" in kind || "embed" in name) return@mapNotNull null
            val capabilities = if (kind.isEmpty()) null else buildSet<String> {
                add("completion")
                if ("tool_use" in item.optJSONArray("capabilities").strings()) add("tools")
                if (kind == "vlm") add("vision")
            }
            val length = item.optInt("loaded_context_length").takeIf { it > 0 } ?: item.optInt("max_context_length")
            Model(id, name, capabilities, length, item.text("quantization"))
        }.sortedBy { it.name }
    }

    // Without LM Studio's own API there is nothing to ask. Compatible servers commonly
    // accept tools and images.
    override suspend fun describe(model: Model) =
        if (model.capabilities != null) model else model.copy(capabilities = setOf("completion", "tools", "vision"))

    override fun buildBody(request: ChatRequest): JSONObject {
        val messages = JSONArray()
        for (message in request.messages) {
            val content: Any = if (message.images.isEmpty()) message.content else JSONArray().apply {
                put(JSONObject().put("type", "text").put("text", message.content))
                for (image in message.images) {
                    // Attached images are always converted to JPEG.
                    val url = JSONObject().put("url", "data:image/jpeg;base64,$image")
                    put(JSONObject().put("type", "image_url").put("image_url", url))
                }
            }
            messages.put(JSONObject().put("role", message.role).put("content", content))
        }
        val body = JSONObject().put("model", request.model).put("messages", messages).put("stream", true)
        if (request.think is String) body.put("reasoning_effort", request.think)
        request.temperature?.let { body.put("temperature", it) }
        return body
    }

    override fun stream(body: JSONObject): Flow<Event> = flow {
        var finished = false
        http.lines("$url/v1/chat/completions", body, key)
            .takeWhile { it.removePrefix("data:").trim() != "[DONE]" }
            .collect { line ->
                if (!line.startsWith("data:")) return@collect
                val data = parse(line.removePrefix("data:"))
                if (!data.isNull("error")) {
                    val error = data.get("error")
                    throw NetError(if (error is JSONObject) error.text("message") else error.toString(), 500)
                }
                for (choice in data.optJSONArray("choices").objects()) {
                    val delta = choice.optJSONObject("delta") ?: JSONObject()
                    // The field name depends on the server version and the model.
                    val thinking = delta.text("reasoning_content").ifEmpty { delta.text("reasoning") }
                    if (thinking.isNotEmpty()) emit(Event.Thinking(thinking))
                    delta.text("content").let { if (it.isNotEmpty()) emit(Event.Content(it)) }
                    for (call in delta.optJSONArray("tool_calls").objects()) {
                        val name = call.optJSONObject("function")?.text("name").orEmpty()
                        if (name.isNotEmpty()) emit(Event.BuiltinCall(name))
                    }
                    if (choice.text("finish_reason").isNotEmpty()) finished = true
                }
            }
        if (!finished) throw interrupted()
        emit(Event.End)
    }
}
