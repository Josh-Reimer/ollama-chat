// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

/** A tool call. [raw] and [error] are set when the model's text could not be read. */
data class ToolCall(
    val id: String,
    val name: String,
    val arguments: Map<String, Any?> = emptyMap(),
    val raw: String? = null,
    val error: String? = null,
)

data class TextFile(val name: String, val text: String)

data class Message(
    val role: String,
    val content: String = "",
    val id: Long = 0,
    val thinking: String = "",
    val toolCalls: List<ToolCall> = emptyList(),
    val toolName: String = "",
    val toolCallId: String = "",
    val isError: Boolean = false,
    val images: List<String> = emptyList(), // base64
    val files: List<TextFile> = emptyList(),
    val error: String = "",
    val stopped: Boolean = false,
    val unanswered: Boolean = false,
    val refusedCall: Boolean = false,
)

data class Conversation(
    val id: String = "",
    val title: String = "",
    val provider: String = "",
    val model: String = "",
    val personality: String = "",
    val systemPrompt: String? = null, // null: use the default
    val tools: Boolean = false,
    val think: String? = null, // null (model default), on, off, low, medium or high
    val temperature: Double? = null,
    val created: Long = 0,
    val updated: Long = 0,
)

data class Memory(val id: Long, val content: String)

data class Personality(val id: String, val name: String, val prompt: String)

data class Config(
    val cloudEnabled: Boolean = true,
    val cloudKey: String = "",
    val ollamaEnabled: Boolean = false,
    val ollamaUrl: String = "",
    val lmEnabled: Boolean = false,
    val lmUrl: String = "",
    val lmKey: String = "",
    val lastProvider: String = "",
    val lastModel: String = "",
    val systemPrompt: String =
        "You are a helpful assistant. Format answers with Markdown when it helps.",
    val includeDate: Boolean = true,
    val autoTitle: Boolean = true,
    val contextLength: Int = 8192,
    val toolsByDefault: Boolean = false,
    val disabledTools: Set<String> = emptySet(),
    val searchProvider: String = "ollama", // or searxng
    val searxngUrl: String = "",
    val maxToolRounds: Int = 8,
    val memoryEnabled: Boolean = true,
    val memoryTools: Boolean = true,
)

interface Store {
    fun conversations(query: String = ""): List<Conversation>
    fun saveConversation(conv: Conversation): Conversation
    fun deleteConversation(id: String)

    fun messages(conversationId: String): List<Message>
    fun addMessage(conversationId: String, message: Message): Message
    fun updateMessage(message: Message)

    /** Delete a message and everything after it. */
    fun truncate(conversationId: String, messageId: Long)

    fun memories(): List<Memory>
    fun addMemory(content: String): Boolean
    fun deleteMemory(id: Long): Boolean

    fun personalities(): List<Personality>
    fun savePersonality(personality: Personality)
    fun deletePersonality(id: String)
}
