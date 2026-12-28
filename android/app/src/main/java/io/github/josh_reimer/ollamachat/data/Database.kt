// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.data

import android.content.ContentValues
import android.content.Context
import android.database.Cursor
import android.database.sqlite.SQLiteDatabase
import android.database.sqlite.SQLiteOpenHelper
import io.github.josh_reimer.ollamachat.core.Conversation
import io.github.josh_reimer.ollamachat.core.Memory
import io.github.josh_reimer.ollamachat.core.Message
import io.github.josh_reimer.ollamachat.core.Personality
import io.github.josh_reimer.ollamachat.core.Store
import io.github.josh_reimer.ollamachat.core.TextFile
import io.github.josh_reimer.ollamachat.core.ToolCall
import io.github.josh_reimer.ollamachat.core.objects
import io.github.josh_reimer.ollamachat.core.text
import java.util.UUID
import org.json.JSONArray
import org.json.JSONObject

class Database(context: Context) : SQLiteOpenHelper(context, "chats.db", null, 1), Store {
    override fun onConfigure(db: SQLiteDatabase) {
        db.setForeignKeyConstraintsEnabled(true)
        db.enableWriteAheadLogging()
    }

    override fun onCreate(db: SQLiteDatabase) {
        db.execSQL(
            """CREATE TABLE conversations (
                id TEXT PRIMARY KEY, title TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                personality TEXT NOT NULL, system_prompt TEXT, options TEXT NOT NULL,
                created INTEGER NOT NULL, updated INTEGER NOT NULL)"""
        )
        db.execSQL(
            """CREATE TABLE messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
                role TEXT NOT NULL, content TEXT NOT NULL, data TEXT NOT NULL)"""
        )
        db.execSQL("CREATE INDEX messages_conversation ON messages(conversation_id, id)")
        // One row for each image, as Android cannot read rows over 2 MB.
        db.execSQL(
            """CREATE TABLE images (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                message_id INTEGER NOT NULL REFERENCES messages(id) ON DELETE CASCADE,
                data TEXT NOT NULL)"""
        )
        db.execSQL("CREATE INDEX images_message ON images(message_id)")
        db.execSQL("CREATE TABLE memories (id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL UNIQUE)")
        db.execSQL("CREATE TABLE personalities (id TEXT PRIMARY KEY, name TEXT NOT NULL, prompt TEXT NOT NULL)")
    }

    override fun onUpgrade(db: SQLiteDatabase, oldVersion: Int, newVersion: Int) = Unit

    private fun <T> query(sql: String, vararg args: String, read: (Cursor) -> T): List<T> =
        readableDatabase.rawQuery(sql, args).use { cursor ->
            buildList { while (cursor.moveToNext()) add(read(cursor)) }
        }

    // Conversations

    override fun conversations(query: String): List<Conversation> {
        val pattern = "%" + query.replace(Regex("""[\\%_]""")) { "\\" + it.value } + "%"
        val filter = if (query.isEmpty()) "" else
            """ WHERE title LIKE ?1 ESCAPE '\' OR id IN (SELECT conversation_id FROM messages
                WHERE role IN ('user', 'assistant') AND content LIKE ?1 ESCAPE '\')"""
        val args = if (query.isEmpty()) emptyArray() else arrayOf(pattern)
        return query("SELECT * FROM conversations$filter ORDER BY updated DESC", *args) {
            val options = JSONObject(it.getString(6))
            Conversation(
                it.getString(0), it.getString(1), it.getString(2), it.getString(3), it.getString(4), it.getString(5),
                tools = options.optBoolean("tools"),
                think = options.text("think").ifEmpty { null },
                temperature = if (options.has("temperature")) options.getDouble("temperature") else null,
                created = it.getLong(7),
                updated = it.getLong(8),
            )
        }
    }

    override fun saveConversation(conv: Conversation): Conversation {
        val now = System.currentTimeMillis()
        val saved = conv.copy(
            id = conv.id.ifEmpty { UUID.randomUUID().toString() },
            created = if (conv.id.isEmpty()) now else conv.created,
            updated = now,
        )
        val options = JSONObject().put("tools", saved.tools)
        saved.think?.let { options.put("think", it) }
        saved.temperature?.let { options.put("temperature", it) }
        val values = ContentValues().apply {
            put("id", saved.id)
            put("title", saved.title)
            put("provider", saved.provider)
            put("model", saved.model)
            put("personality", saved.personality)
            put("system_prompt", saved.systemPrompt)
            put("options", options.toString())
            put("created", saved.created)
            put("updated", saved.updated)
        }
        // Not a replacement, which would delete the messages.
        if (conv.id.isEmpty()) writableDatabase.insertOrThrow("conversations", null, values)
        else writableDatabase.update("conversations", values, "id = ?", arrayOf(saved.id))
        return saved
    }

    override fun deleteConversation(id: String) {
        writableDatabase.delete("conversations", "id = ?", arrayOf(id))
    }

    // Messages

    override fun messages(conversationId: String): List<Message> {
        val images = query(
            "SELECT message_id, data FROM images WHERE message_id IN (SELECT id FROM messages WHERE conversation_id = ?) ORDER BY id",
            conversationId,
        ) { it.getLong(0) to it.getString(1) }.groupBy({ it.first }, { it.second })
        return query("SELECT id, role, content, data FROM messages WHERE conversation_id = ? ORDER BY id", conversationId) {
            val id = it.getLong(0)
            decode(id, it.getString(1), it.getString(2), JSONObject(it.getString(3))).copy(images = images[id].orEmpty())
        }
    }

    private fun values(message: Message) = ContentValues().apply {
        put("role", message.role)
        put("content", message.content)
        put("data", encode(message).toString())
    }

    override fun addMessage(conversationId: String, message: Message): Message {
        val db = writableDatabase
        db.beginTransaction()
        try {
            val id = db.insertOrThrow("messages", null, values(message).apply { put("conversation_id", conversationId) })
            for (image in message.images) {
                db.insertOrThrow("images", null, ContentValues().apply { put("message_id", id); put("data", image) })
            }
            db.setTransactionSuccessful()
            return message.copy(id = id)
        } finally {
            db.endTransaction()
        }
    }

    override fun updateMessage(message: Message) {
        writableDatabase.update("messages", values(message), "id = ?", arrayOf(message.id.toString()))
    }

    override fun truncate(conversationId: String, messageId: Long) {
        writableDatabase.delete("messages", "conversation_id = ? AND id >= ?", arrayOf(conversationId, messageId.toString()))
    }

    // Memories

    override fun memories() = query("SELECT id, content FROM memories ORDER BY id DESC") { Memory(it.getLong(0), it.getString(1)) }

    override fun addMemory(content: String): Boolean {
        val clean = content.trim().replace(Regex("\\s+"), " ")
        val values = ContentValues().apply { put("content", clean) }
        return clean.isNotEmpty() &&
            writableDatabase.insertWithOnConflict("memories", null, values, SQLiteDatabase.CONFLICT_IGNORE) >= 0
    }

    override fun deleteMemory(id: Long) = writableDatabase.delete("memories", "id = ?", arrayOf(id.toString())) > 0

    // Custom personalities

    override fun personalities() = query("SELECT id, name, prompt FROM personalities ORDER BY name") {
        Personality(it.getString(0), it.getString(1), it.getString(2))
    }

    override fun savePersonality(personality: Personality) {
        val values = ContentValues().apply {
            put("id", personality.id.ifEmpty { UUID.randomUUID().toString() })
            put("name", personality.name)
            put("prompt", personality.prompt)
        }
        writableDatabase.replaceOrThrow("personalities", null, values)
    }

    override fun deletePersonality(id: String) {
        writableDatabase.delete("personalities", "id = ?", arrayOf(id))
    }

    private fun encode(message: Message) = JSONObject().apply {
        if (message.thinking.isNotEmpty()) put("thinking", message.thinking)
        if (message.toolCalls.isNotEmpty()) {
            put("tool_calls", JSONArray(message.toolCalls.map {
                JSONObject().put("id", it.id).put("name", it.name).put("arguments", JSONObject(it.arguments))
                    .put("raw", it.raw).put("error", it.error)
            }))
        }
        if (message.toolName.isNotEmpty()) put("tool_name", message.toolName)
        if (message.toolCallId.isNotEmpty()) put("tool_call_id", message.toolCallId)
        if (message.files.isNotEmpty()) {
            put("files", JSONArray(message.files.map { JSONObject().put("name", it.name).put("text", it.text) }))
        }
        if (message.error.isNotEmpty()) put("error", message.error)
        if (message.isError) put("is_error", true)
        if (message.stopped) put("stopped", true)
        if (message.unanswered) put("unanswered", true)
    }

    @Suppress("UNCHECKED_CAST")
    private fun decode(id: Long, role: String, content: String, data: JSONObject) = Message(
        role, content, id,
        thinking = data.text("thinking"),
        toolCalls = data.optJSONArray("tool_calls").objects().map {
            ToolCall(
                it.text("id"), it.text("name"), plain(it.getJSONObject("arguments")) as Map<String, Any?>,
                it.text("raw").ifEmpty { null }, it.text("error").ifEmpty { null },
            )
        },
        toolName = data.text("tool_name"),
        toolCallId = data.text("tool_call_id"),
        isError = data.optBoolean("is_error"),
        files = data.optJSONArray("files").objects().map { TextFile(it.text("name"), it.text("text")) },
        error = data.text("error"),
        stopped = data.optBoolean("stopped"),
        unanswered = data.optBoolean("unanswered"),
    )

    private fun plain(value: Any?): Any? = when (value) {
        is JSONObject -> value.keys().asSequence().associateWith { plain(value.get(it)) }
        is JSONArray -> (0 until value.length()).map { plain(value.get(it)) }
        JSONObject.NULL -> null
        else -> value
    }
}
