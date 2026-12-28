// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

import java.net.URLEncoder
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlinx.coroutines.CancellationException
import org.json.JSONArray
import org.json.JSONObject

private const val OUTPUT_LIMIT = 20000

class ToolError(message: String) : Exception(message)

class Tool(
    val name: String,
    val title: String,
    val description: String,
    val parameters: Schema,
    val subtitle: String = "",
    val run: suspend (Map<String, Any?>) -> String,
)

private fun schema(vararg properties: Triple<String, String, String>, required: List<String>): Schema = mapOf(
    "type" to "object",
    "properties" to properties.associate { (name, type, text) -> name to mapOf("type" to type, "description" to text) },
    "required" to required,
)

fun clip(text: String, limit: Int = OUTPUT_LIMIT) =
    if (text.length <= limit) text else text.take(limit) + "\n[truncated: ${text.length - limit} more characters]"

/** Collects the enabled tools and runs them. */
class ToolBox(private val http: Http, private val store: Store, private val config: () -> Config) {
    val builtin = listOf(
        Tool(
            "get_current_time", "Current Time", "Get the current local date and time.",
            schema(required = emptyList()), "Tell the model the date and time",
        ) { ZonedDateTime.now().format(DateTimeFormatter.ofPattern("EEEE, yyyy-MM-dd HH:mm:ss zzz ('UTC'Z)", Locale.ENGLISH)) },
        Tool(
            "calculate", "Calculator", "Evaluate an arithmetic expression exactly, e.g. sqrt(2) * 3**4.",
            schema(Triple("expression", "string", "The expression"), required = listOf("expression")), "Exact arithmetic",
        ) { Calculator.calculate(it["expression"].toString()) },
        Tool(
            "web_search", "Web Search", "Search the web. Returns titles, addresses and excerpts.",
            schema(
                Triple("query", "string", "What to search for"),
                Triple("max_results", "integer", "Number of results, 1 to 10"),
                required = listOf("query"),
            ),
            "Uses the search service chosen below",
        ) { search(it["query"].toString(), ((it["max_results"] as? Long) ?: 5L).coerceIn(1, 10).toInt()) },
        Tool(
            "web_fetch", "Read Web Pages", "Fetch the text of a web page.",
            schema(Triple("url", "string", "Address of the page"), required = listOf("url")),
            "Uses Ollama’s service, needs an Ollama API key",
        ) {
            val page = web("web_fetch", JSONObject().put("url", it["url"].toString()))
            clip("${page.text("title")}\n\n${page.text("content")}")
        },
    )

    private val memoryTools = listOf(
        Tool(
            "save_memory", "Save Memory",
            "Save a lasting fact about the user, such as a preference, their name or an ongoing " +
                "project, for use in future conversations. Only save what the user stated and will " +
                "still matter later. Never save passwords or other secrets.",
            schema(Triple("content", "string", "One short, complete fact"), required = listOf("content")),
        ) {
            val content = it["content"].toString()
            if (content.length > 500) throw ToolError("memories must be shorter than 500 characters")
            if (store.addMemory(content)) "Saved." else "This was already saved."
        },
        Tool(
            "forget_memory", "Forget Memory", "Delete a saved memory when it is wrong or the user asks for it.",
            schema(
                Triple("memory_id", "integer", "The number in brackets before the memory"),
                required = listOf("memory_id"),
            ),
        ) {
            if (!store.deleteMemory(it["memory_id"] as Long)) throw ToolError("there is no memory with that number")
            "Deleted."
        },
    )

    private suspend fun web(endpoint: String, body: JSONObject): JSONObject {
        val key = config().cloudKey.ifEmpty { throw ToolError("web access needs an Ollama API key, set in Settings") }
        return http.json("$CLOUD_URL/api/$endpoint", body, key)
    }

    private suspend fun search(query: String, count: Int): String {
        val results = if (config().searchProvider == "searxng") searxng(query).take(count)
        else web("web_search", JSONObject().put("query", query).put("max_results", count)).optJSONArray("results").objects()
        return results.joinToString("\n\n") {
            "${it.text("title")}\n${it.text("url")}\n" + clip(it.text("content"), 2000)
        }.ifEmpty { "No results." }
    }

    private suspend fun searxng(query: String): List<JSONObject> {
        val url = cleanUrl(config().searxngUrl).removeSuffix("/search")
        val data = try {
            http.json("$url/search?q=${URLEncoder.encode(query, "UTF-8")}&format=json")
        } catch (error: NetError) {
            throw ToolError(
                when (error.status) {
                    403 -> "SearXNG refused the request. Its settings.yml must list json under search: formats:"
                    429 -> "SearXNG is limiting requests. Its limiter may be blocking apps"
                    else -> "SearXNG at $url: ${error.message}"
                }
            )
        }
        val results = data.optJSONArray("results").objects()
        val failed = data.optJSONArray("unresponsive_engines")
        if (results.isEmpty() && failed != null && failed.length() > 0) {
            // Otherwise the model would conclude that nothing exists.
            val reasons = (0 until failed.length()).joinToString { (failed.opt(it) as? JSONArray).strings().joinToString(": ") }
            throw ToolError("SearXNG's search engines failed ($reasons)")
        }
        return results
    }

    /** What a tool still needs before it can be used, or "". */
    fun missing(name: String): String {
        val searxng = config().searchProvider == "searxng"
        return when {
            name == "web_search" && searxng -> if (config().searxngUrl.isBlank()) "Needs a SearXNG address" else ""
            name == "web_search" || name == "web_fetch" ->
                if (config().cloudKey.isEmpty()) "Needs an Ollama API key" else ""
            else -> ""
        }
    }

    fun available(tools: Boolean, memory: Boolean): Map<String, Tool> = buildList {
        if (tools) addAll(builtin.filter { it.name !in config().disabledTools && missing(it.name).isEmpty() })
        if (memory) addAll(memoryTools)
    }.associateBy { it.name }

    /** Run a tool. Returns the text and whether it failed; failures go back to the model. */
    suspend fun run(tool: Tool, arguments: Map<String, Any?>): Pair<String, Boolean> = try {
        val missing = (tool.parameters["required"] as List<*>).filter { it !in arguments }
        if (missing.isNotEmpty()) throw ToolError("missing arguments: ${missing.joinToString()}")
        tool.run(arguments) to false
    } catch (error: CancellationException) {
        throw error
    } catch (error: Exception) {
        "Error: ${error.message}" to true
    }
}
