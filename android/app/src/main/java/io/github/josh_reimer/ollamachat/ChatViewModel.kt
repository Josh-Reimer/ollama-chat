// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat

import android.app.Application
import android.content.ContentResolver
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import io.github.josh_reimer.ollamachat.core.ChatView
import io.github.josh_reimer.ollamachat.core.Config
import io.github.josh_reimer.ollamachat.core.Conversation
import io.github.josh_reimer.ollamachat.core.Engine
import io.github.josh_reimer.ollamachat.core.Http
import io.github.josh_reimer.ollamachat.core.Memory
import io.github.josh_reimer.ollamachat.core.Message
import io.github.josh_reimer.ollamachat.core.Model
import io.github.josh_reimer.ollamachat.core.ModelRegistry
import io.github.josh_reimer.ollamachat.core.NetError
import io.github.josh_reimer.ollamachat.core.Personality
import io.github.josh_reimer.ollamachat.core.TextFile
import io.github.josh_reimer.ollamachat.core.ToolBox
import io.github.josh_reimer.ollamachat.core.builtinPersonalities
import io.github.josh_reimer.ollamachat.data.Database
import io.github.josh_reimer.ollamachat.data.Preferences
import java.io.ByteArrayOutputStream
import java.io.IOException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

private const val MAX_FILE = 200_000 // characters

/** An open chat. It keeps writing when another chat is shown. */
class Session(conv: Conversation, stored: List<Message> = emptyList()) : ChatView {
    var conv by mutableStateOf(conv)
    val messages = mutableStateListOf<Message>().apply { addAll(stored) }
    var busy by mutableStateOf(false)
    var draft by mutableStateOf("")
    var images by mutableStateOf(emptyList<String>())
    var files by mutableStateOf(emptyList<TextFile>())
    var editing by mutableStateOf<Message?>(null)
    var job: Job? = null

    override fun messageAdded(message: Message) {
        messages += message
    }

    override fun messageChanged(message: Message) {
        val index = messages.indexOfLast { it.id == message.id }
        if (index >= 0) messages[index] = message
    }
}

class ChatViewModel(app: Application) : AndroidViewModel(app) {
    private val store = Database(app)
    private val preferences = Preferences(app)
    private val http = Http()

    var config by mutableStateOf(preferences.load())
        private set
    private val registry = ModelRegistry(http) { config }
    val toolbox = ToolBox(http, store) { config }
    private val engine = Engine(store, { config }, registry, toolbox)

    var models by mutableStateOf(emptyList<Model>())
        private set
    var errors by mutableStateOf(emptyList<String>())
        private set
    var loading by mutableStateOf(false)
        private set
    var query by mutableStateOf("")
        private set
    var conversations by mutableStateOf(store.conversations())
        private set
    var memories by mutableStateOf(store.memories())
        private set
    var personalities by mutableStateOf(builtinPersonalities + store.personalities())
        private set
    var notice by mutableStateOf<String?>(null)
    var session by mutableStateOf(newSession())
        private set
    private val running = mutableMapOf<String, Session>()
    private var refreshing: Job? = null

    init {
        refresh()
    }

    // Settings

    fun update(change: Config) {
        preferences.save(change, config)
        config = change
    }

    fun refresh() {
        refreshing?.cancel()
        refreshing = viewModelScope.launch {
            loading = true
            registry.refresh()
            models = registry.models
            errors = registry.errors
            if (session.conv.model.isEmpty()) models.firstOrNull()?.let { choose(it) }
            describe()
            loading = false
        }
    }

    /** Learn what the chosen model can do, such as whether it accepts images. */
    private suspend fun describe() {
        try {
            registry.described(session.conv.provider, session.conv.model)
            models = registry.models
        } catch (_: NetError) {
            // Reported when a message is sent.
        }
    }

    fun model(session: Session) = models.firstOrNull { it.provider == session.conv.provider && it.name == session.conv.model }

    fun providerName(id: String) = registry.providers[id]?.name ?: id

    fun addMemory(text: String) {
        store.addMemory(text)
        memories = store.memories()
    }

    fun deleteMemory(memory: Memory) {
        store.deleteMemory(memory.id)
        memories = store.memories()
    }

    fun savePersonality(personality: Personality) {
        store.savePersonality(personality)
        personalities = builtinPersonalities + store.personalities()
    }

    fun deletePersonality(personality: Personality) {
        store.deletePersonality(personality.id)
        personalities = builtinPersonalities + store.personalities()
    }

    // Chats

    private fun newSession() =
        Session(Conversation(provider = config.lastProvider, model = config.lastModel, tools = config.toolsByDefault))

    fun newChat() {
        session = newSession()
    }

    fun open(conv: Conversation) {
        if (conv.id == session.conv.id) return
        session = running[conv.id] ?: Session(conv, store.messages(conv.id))
        viewModelScope.launch { describe() }
    }

    fun search(text: String) {
        query = text
        conversations = store.conversations(text.trim())
    }

    private fun save(target: Session, conv: Conversation) {
        target.conv = store.saveConversation(conv)
        search(query)
    }

    /** Change the chat's options. A chat without messages is not stored yet. */
    fun change(conv: Conversation) {
        if (conv.id.isEmpty()) session.conv = conv else save(session, conv)
    }

    fun choose(model: Model) {
        change(session.conv.copy(provider = model.provider, model = model.name))
        update(config.copy(lastProvider = model.provider, lastModel = model.name))
        viewModelScope.launch { describe() }
    }

    fun rename(conv: Conversation, title: String) {
        if (title.isBlank()) return
        val target = if (conv.id == session.conv.id) session else running[conv.id] ?: Session(conv)
        save(target, target.conv.copy(title = title.trim()))
    }

    fun delete(conv: Conversation) {
        val target = running[conv.id]
        if (conv.id == session.conv.id) newChat()
        viewModelScope.launch {
            // Its last changes must not be written after the chat is gone.
            target?.job?.apply { cancel(); join() }
            store.deleteConversation(conv.id)
            search(query)
        }
    }

    // Messages

    fun send() {
        val target = session
        val text = target.draft.trim()
        if (target.busy || text.isEmpty() && target.images.isEmpty() && target.files.isEmpty()) return
        if (target.conv.model.isEmpty()) {
            notice = "Choose a model first"
            return
        }
        target.editing?.let { truncate(target, it) }
        val title = target.conv.title.ifEmpty { text.lineSequence().first().take(60).ifEmpty { "New chat" } }
        val first = target.conv.id.isEmpty()
        save(target, target.conv.copy(title = title))
        target.messages += store.addMessage(target.conv.id, Message("user", text, images = target.images, files = target.files))
        target.draft = ""
        target.images = emptyList()
        target.files = emptyList()
        target.editing = null
        answer(target, first && config.autoTitle)
    }

    private fun answer(target: Session, nameIt: Boolean = false) {
        val id = target.conv.id
        running[id] = target
        target.busy = true
        target.job = viewModelScope.launch {
            try {
                engine.run(target.conv, target.messages.toList(), target)
            } finally {
                target.busy = false
                running -= id
                memories = store.memories() // the model may have saved some
            }
            if (nameIt && target.messages.last().run { error.isEmpty() && content.isNotEmpty() }) {
                val before = target.conv.title
                val title = engine.makeTitle(target.conv, target.messages.toList())
                val exists = conversations.any { it.id == id } || query.isNotEmpty()
                if (title != null && exists && target.conv.title == before) save(target, target.conv.copy(title = title))
            }
        }
    }

    fun stop() {
        session.job?.cancel()
    }

    private fun truncate(target: Session, from: Message) {
        val index = target.messages.indexOfFirst { it.id == from.id }
        if (index < 0) return
        store.truncate(target.conv.id, from.id)
        target.messages.removeRange(index, target.messages.size)
    }

    /** Answer the last user message again. */
    fun retry() {
        val target = session
        val last = target.messages.indexOfLast { it.role == "user" }
        if (target.busy || last < 0) return
        target.messages.getOrNull(last + 1)?.let { truncate(target, it) }
        answer(target)
    }

    fun edit(message: Message) {
        session.editing = message
        session.draft = message.content
        session.images = message.images
        session.files = message.files
    }

    fun cancelEdit() {
        session.editing = null
        session.draft = ""
        session.images = emptyList()
        session.files = emptyList()
    }

    fun attach(uris: List<Uri>) {
        val target = session
        val resolver = getApplication<Application>().contentResolver
        viewModelScope.launch {
            for (uri in uris) {
                try {
                    if (resolver.getType(uri)?.startsWith("image/") == true) {
                        target.images += withContext(Dispatchers.IO) { readImage(resolver, uri) }
                    } else {
                        target.files += withContext(Dispatchers.IO) { readText(resolver, uri) }
                    }
                } catch (error: IOException) {
                    notice = error.message ?: "The file could not be read"
                } catch (_: SecurityException) {
                    notice = "The file could not be read"
                }
            }
        }
    }

    private fun readImage(resolver: ContentResolver, uri: Uri): String {
        val full = if (Build.VERSION.SDK_INT >= 28) {
            ImageDecoder.decodeBitmap(ImageDecoder.createSource(resolver, uri)) { decoder, info, _ ->
                decoder.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val scale = 1280f / maxOf(info.size.width, info.size.height)
                if (scale < 1) decoder.setTargetSize(
                    (info.size.width * scale).toInt().coerceAtLeast(1), (info.size.height * scale).toInt().coerceAtLeast(1),
                )
            }
        } else {
            @Suppress("DEPRECATION")
            val bitmap = MediaStore.Images.Media.getBitmap(resolver, uri)
            val scale = minOf(1f, 1280f / maxOf(bitmap.width, bitmap.height))
            Bitmap.createScaledBitmap(
                bitmap, (bitmap.width * scale).toInt().coerceAtLeast(1), (bitmap.height * scale).toInt().coerceAtLeast(1), true,
            )
        }
        val bytes = ByteArrayOutputStream().also { full.compress(Bitmap.CompressFormat.JPEG, 85, it) }
        return Base64.encodeToString(bytes.toByteArray(), Base64.NO_WRAP)
    }

    private fun readText(resolver: ContentResolver, uri: Uri): TextFile {
        val name = resolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)
            ?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "file"
        val stream = resolver.openInputStream(uri) ?: throw IOException("$name could not be opened")
        val buffer = CharArray(MAX_FILE + 1)
        var size = 0
        stream.reader().use {
            while (size < buffer.size) {
                val count = it.read(buffer, size, buffer.size - size)
                if (count < 0) break
                size += count
            }
        }
        if (size > MAX_FILE) throw IOException("$name is too long")
        val text = String(buffer, 0, size)
        if ('\u0000' in text || '\uFFFD' in text) throw IOException("$name is not a text file")
        return TextFile(name, text)
    }
}
