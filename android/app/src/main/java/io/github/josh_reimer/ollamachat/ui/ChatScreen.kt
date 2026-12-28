// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.ui

import android.graphics.BitmapFactory
import android.util.Base64
import androidx.activity.compose.BackHandler
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.focusable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.ArrowDropDown
import androidx.compose.material.icons.filled.Menu
import androidx.compose.material.icons.filled.MoreVert
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DrawerValue
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilledIconButton
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.ModalBottomSheet
import androidx.compose.material3.ModalDrawerSheet
import androidx.compose.material3.ModalNavigationDrawer
import androidx.compose.material3.NavigationDrawerItem
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Slider
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.rememberDrawerState
import androidx.compose.material3.rememberModalBottomSheetState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import io.github.josh_reimer.ollamachat.ChatViewModel
import io.github.josh_reimer.ollamachat.Session
import io.github.josh_reimer.ollamachat.core.Alf
import io.github.josh_reimer.ollamachat.core.Conversation
import io.github.josh_reimer.ollamachat.core.Message
import kotlinx.coroutines.launch

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun ChatScreen(model: ChatViewModel, openSettings: () -> Unit) {
    val drawer = rememberDrawerState(DrawerValue.Closed)
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val session = model.session
    var choosing by remember { mutableStateOf(false) }
    var options by remember { mutableStateOf(false) }

    LaunchedEffect(model.notice) {
        model.notice?.let {
            snackbar.showSnackbar(it)
            model.notice = null
        }
    }
    BackHandler(drawer.isOpen) { scope.launch { drawer.close() } }

    ModalNavigationDrawer(
        drawerState = drawer,
        drawerContent = {
            ModalDrawerSheet {
                ChatList(model, openSettings) { scope.launch { drawer.close() } }
            }
        },
    ) {
        Scaffold(
            topBar = {
                TopAppBar(
                    title = {
                        Row(
                            Modifier.clip(RoundedCornerShape(8.dp)).clickable { choosing = true }.padding(6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                session.conv.model.ifEmpty { "Choose a model" }, Modifier.weight(1f, fill = false),
                                style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            )
                            Icon(Icons.Default.ArrowDropDown, null)
                        }
                    },
                    navigationIcon = {
                        IconButton({ scope.launch { drawer.open() } }) { Icon(Icons.Default.Menu, "Chats") }
                    },
                    actions = {
                        IconButton({ options = true }) { Icon(Icons.Default.MoreVert, "Chat options") }
                        IconButton(model::newChat) { Icon(Icons.Default.Add, "New chat") }
                    },
                )
            },
            bottomBar = { Composer(model, session) },
            snackbarHost = { SnackbarHost(snackbar) },
        ) { padding ->
            Box(Modifier.padding(padding).fillMaxSize()) {
                if (session.messages.isEmpty()) Welcome(model, openSettings)
                else key(session) { Messages(model, session) }
            }
        }
    }
    if (choosing) ModelSheet(model) { choosing = false }
    if (options) OptionsSheet(model) { options = false }
}

@Composable
private fun ColumnScope.ChatList(model: ChatViewModel, openSettings: () -> Unit, close: () -> Unit) {
    var renaming by remember { mutableStateOf<Conversation?>(null) }
    // An open drawer focuses its first item. If that were the search field, the keyboard
    // would cover the chats.
    Text(
        "Chats", Modifier.focusable().semantics { heading() }.padding(start = 28.dp, top = 20.dp),
        style = MaterialTheme.typography.titleLarge,
    )
    OutlinedTextField(
        model.query, model::search, Modifier.fillMaxWidth().padding(16.dp),
        placeholder = { Text("Search chats") }, singleLine = true,
    )
    LazyColumn(Modifier.weight(1f).padding(horizontal = 12.dp)) {
        items(model.conversations, key = { it.id }) { conv ->
            var menu by remember { mutableStateOf(false) }
            NavigationDrawerItem(
                label = { Text(conv.title, maxLines = 1, overflow = TextOverflow.Ellipsis) },
                selected = conv.id == model.session.conv.id,
                onClick = { model.open(conv); close() },
                badge = {
                    Box {
                        IconButton({ menu = true }) { Icon(Icons.Default.MoreVert, "Actions for ${conv.title}") }
                        DropdownMenu(menu, { menu = false }) {
                            DropdownMenuItem({ Text("Rename") }, { menu = false; renaming = conv })
                            DropdownMenuItem({ Text("Delete") }, { menu = false; model.delete(conv) })
                        }
                    }
                },
            )
        }
    }
    NavigationDrawerItem(
        label = { Text("Settings") }, selected = false, onClick = { close(); openSettings() },
        modifier = Modifier.padding(12.dp), icon = { Icon(Icons.Default.Settings, null) },
    )
    renaming?.let { conv ->
        TextDialog("Rename chat", listOf("Title" to conv.title), { renaming = null }) { model.rename(conv, it.first()) }
    }
}

@Composable
private fun Welcome(model: ChatViewModel, openSettings: () -> Unit) {
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(32.dp),
        Arrangement.Center, Alignment.CenterHorizontally,
    ) {
        when {
            model.loading && model.models.isEmpty() -> CircularProgressIndicator()
            model.models.isEmpty() -> {
                Text("Connect a service", style = MaterialTheme.typography.headlineSmall)
                Text(
                    model.errors.joinToString("\n\n").ifEmpty {
                        "Add an Ollama Cloud key, or the address of a computer that runs Ollama or LM Studio."
                    },
                    Modifier.padding(vertical = 16.dp), color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                TextButton(openSettings) { Text("Open Settings") }
            }
            else -> Text("What’s on your mind?", style = MaterialTheme.typography.headlineSmall)
        }
    }
}

// Messages

@Composable
private fun Messages(model: ChatViewModel, session: Session) {
    val list = rememberLazyListState()
    var follow by remember { mutableStateOf(true) }
    LaunchedEffect(list) {
        snapshotFlow { list.isScrollInProgress to list.canScrollForward }.collect { (scrolling, more) ->
            if (!more) follow = true else if (scrolling) follow = false
        }
    }
    LaunchedEffect(session) {
        // The buttons that appear at the end and the keyboard move the end as well.
        snapshotFlow {
            listOf(session.messages.lastOrNull(), session.busy, list.layoutInfo.viewportSize)
        }.collect {
            withFrameNanos {} // let the change be laid out first
            if (session.messages.lastOrNull()?.role == "user") follow = true
            if (follow) list.scrollToItem(session.messages.size) // the empty item at the end
        }
    }
    val lastUser = session.messages.indexOfLast { it.role == "user" }
    LazyColumn(
        Modifier.fillMaxSize(), list,
        contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        items(session.messages.size, { session.messages[it].id }) { index ->
            val message = session.messages[index]
            val last = index == session.messages.lastIndex
            when (message.role) {
                "user" -> UserMessage(message, !session.busy) { model.edit(message) }
                "tool" -> Unit // shown with its call
                else -> {
                    val results = session.messages.subList(index + 1, session.messages.size)
                        .takeWhile { it.role == "tool" }.associateBy { it.toolCallId }
                    AssistantMessage(message, results, session.busy, last, index > lastUser, model::retry)
                }
            }
        }
        item(key = "end") { Spacer(Modifier.height(1.dp)) }
    }
}

@Composable
private fun UserMessage(message: Message, editable: Boolean, edit: () -> Unit) {
    val copy = rememberCopy()
    var menu by remember { mutableStateOf(false) }
    Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.End) {
        Box {
            Surface(
                { menu = true }, Modifier.widthIn(max = 320.dp), shape = RoundedCornerShape(20.dp),
                color = MaterialTheme.colorScheme.primaryContainer,
            ) {
                Column(Modifier.padding(horizontal = 16.dp, vertical = 10.dp), Arrangement.spacedBy(8.dp)) {
                    message.images.forEach { Picture(it, Modifier.widthIn(max = 260.dp)) }
                    message.files.forEach { Text("📄 ${it.name}", style = MaterialTheme.typography.labelLarge) }
                    if (message.content.isNotEmpty()) Text(message.content)
                }
            }
            DropdownMenu(menu, { menu = false }) {
                DropdownMenuItem({ Text("Copy") }, { menu = false; copy(message.content) })
                DropdownMenuItem({ Text("Edit") }, { menu = false; edit() }, enabled = editable)
            }
        }
    }
}

@Composable
private fun Picture(data: String, modifier: Modifier) {
    val bitmap = remember(data) {
        val bytes = Base64.decode(data, Base64.DEFAULT)
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
    }
    if (bitmap != null) Image(bitmap, "Attached image", modifier.clip(RoundedCornerShape(12.dp)), contentScale = ContentScale.Fit)
}

@Composable
private fun AssistantMessage(
    message: Message, results: Map<String, Message>, busy: Boolean, last: Boolean, latest: Boolean, retry: () -> Unit,
) {
    val copy = rememberCopy()
    val colors = MaterialTheme.colorScheme
    val writing = busy && last
    Column(Modifier.fillMaxWidth(), Arrangement.spacedBy(8.dp)) {
        if (message.thinking.isNotEmpty()) {
            Expandable(if (writing && message.content.isEmpty()) "Thinking…" else "Thoughts", message.thinking)
        }
        if (message.content.isNotEmpty()) SelectionContainer { MarkdownText(message.content) }
        for (call in message.toolCalls) {
            val result = results[call.id]
            val state = when {
                result?.isError == true -> "failed"
                result != null -> "done"
                busy && latest -> "running…"
                else -> "cancelled"
            }
            Expandable("${call.name} · $state", Alf.encodeCall(call) + (result?.let { "\n\n" + it.content } ?: ""), mono = true)
        }
        if (writing && message.content.isEmpty() && message.toolCalls.isEmpty()) {
            CircularProgressIndicator(Modifier.size(20.dp), strokeWidth = 2.dp)
        }
        if (message.error.isNotEmpty()) Text(message.error, color = colors.error)
        if (message.stopped) Text("Stopped", color = colors.onSurfaceVariant)
        if (message.unanswered) Text("The model did not write an answer.", color = colors.onSurfaceVariant)
        if (!writing && message.toolCalls.isEmpty()) Row {
            if (message.content.isNotEmpty()) TextButton({ copy(message.content) }) { Text("Copy") }
            if (last && !busy) TextButton(retry) { Text("Try again") }
        }
    }
}

@Composable
private fun Expandable(title: String, text: String, mono: Boolean = false) {
    var open by remember { mutableStateOf(false) }
    val colors = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(colors.surfaceContainer)) {
        Row(
            Modifier.fillMaxWidth().clickable(onClickLabel = if (open) "Hide" else "Show") { open = !open }.padding(12.dp),
            Arrangement.SpaceBetween,
        ) {
            Text(title, style = MaterialTheme.typography.labelLarge, color = colors.onSurfaceVariant)
            Text(if (open) "Hide" else "Show", style = MaterialTheme.typography.labelLarge, color = colors.primary)
        }
        if (open) SelectionContainer {
            Text(
                text, Modifier.padding(start = 12.dp, end = 12.dp, bottom = 12.dp),
                style = MaterialTheme.typography.bodyMedium, color = colors.onSurfaceVariant,
                fontFamily = if (mono) FontFamily.Monospace else null,
            )
        }
    }
}

// Composer

@Composable
private fun Composer(model: ChatViewModel, session: Session) {
    val photos = rememberLauncherForActivityResult(ActivityResultContracts.GetMultipleContents(), model::attach)
    val documents = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments(), model::attach)
    var menu by remember { mutableStateOf(false) }
    val sees = model.model(session)?.supports("vision") == true
    Surface(color = MaterialTheme.colorScheme.surfaceContainerLow) {
        Column(Modifier.navigationBarsPadding().imePadding().padding(horizontal = 8.dp, vertical = 6.dp)) {
            if (session.editing != null) Row(verticalAlignment = Alignment.CenterVertically) {
                Text("Editing. Later messages will be replaced.", Modifier.weight(1f).padding(start = 8.dp), style = MaterialTheme.typography.labelMedium)
                TextButton(model::cancelEdit) { Text("Cancel") }
            }
            if (session.images.isNotEmpty() || session.files.isNotEmpty()) {
                Row(Modifier.horizontalScroll(rememberScrollState()), Arrangement.spacedBy(8.dp)) {
                    session.images.forEachIndexed { index, _ ->
                        InputChip(false, { session.images = session.images.filterIndexed { i, _ -> i != index } }, { Text("Image ${index + 1} ✕") })
                    }
                    session.files.forEachIndexed { index, file ->
                        InputChip(false, { session.files = session.files.filterIndexed { i, _ -> i != index } }, { Text("${file.name} ✕") })
                    }
                }
            }
            if (session.images.isNotEmpty() && !sees) Text(
                "This model may not accept images.", Modifier.padding(start = 8.dp),
                style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.error,
            )
            Row(verticalAlignment = Alignment.Bottom) {
                Box {
                    IconButton({ menu = true }, Modifier.padding(bottom = 4.dp)) { Icon(Icons.Default.Add, "Attach") }
                    DropdownMenu(menu, { menu = false }) {
                        DropdownMenuItem({ Text("Images") }, { menu = false; photos.launch("image/*") }, enabled = sees)
                        DropdownMenuItem({ Text("Text files") }, { menu = false; documents.launch(arrayOf("*/*")) })
                    }
                }
                OutlinedTextField(
                    session.draft, { session.draft = it }, Modifier.weight(1f),
                    placeholder = { Text("Message") }, maxLines = 6, shape = RoundedCornerShape(24.dp),
                )
                Box(Modifier.padding(start = 6.dp, bottom = 4.dp)) {
                    if (session.busy) FilledIconButton(model::stop, Modifier.semantics { contentDescription = "Stop" }) {
                        Box(Modifier.size(14.dp).background(MaterialTheme.colorScheme.onPrimary, RoundedCornerShape(3.dp)))
                    } else FilledIconButton(
                        model::send,
                        enabled = session.draft.isNotBlank() || session.images.isNotEmpty() || session.files.isNotEmpty(),
                    ) { Icon(Icons.AutoMirrored.Filled.Send, "Send") }
                }
            }
            FilterChip(
                session.conv.tools, { model.change(session.conv.copy(tools = !session.conv.tools)) },
                { Text(if (session.conv.tools) "Tools on" else "Tools off") }, Modifier.padding(start = 8.dp),
            )
        }
    }
}

// Sheets

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ModelSheet(model: ChatViewModel, close: () -> Unit) {
    var filter by remember { mutableStateOf("") }
    ModalBottomSheet(close, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        OutlinedTextField(
            filter, { filter = it }, Modifier.fillMaxWidth().padding(horizontal = 16.dp),
            placeholder = { Text("Search models") }, singleLine = true,
        )
        val shown = model.models.filter { it.name.contains(filter.trim(), ignoreCase = true) }
        LazyColumn(Modifier.weight(1f, fill = false).padding(vertical = 8.dp)) {
            items(model.errors) { Text(it, Modifier.padding(16.dp), color = MaterialTheme.colorScheme.error) }
            if (shown.isEmpty() && model.errors.isEmpty()) item {
                Text(if (model.loading) "Loading…" else "No models found.", Modifier.padding(16.dp))
            }
            shown.groupBy { it.provider }.forEach { (provider, group) ->
                item(key = provider) { SectionTitle(model.providerName(provider)) }
                items(group, key = { provider + "/" + it.name }) { item ->
                    val conv = model.session.conv
                    ChoiceRow(
                        listOf(item.name, item.detail).filter { it.isNotEmpty() }.joinToString(" · "),
                        item.provider == conv.provider && item.name == conv.model,
                    ) {
                        model.choose(item)
                        close()
                    }
                }
            }
        }
        TextButton(model::refresh, Modifier.padding(horizontal = 8.dp).navigationBarsPadding(), enabled = !model.loading) {
            Text(if (model.loading) "Refreshing…" else "Refresh")
        }
    }
}

private val THINKING = listOf(null to "Default", "off" to "Off", "on" to "On", "low" to "Low", "medium" to "Medium", "high" to "High")

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun OptionsSheet(model: ChatViewModel, close: () -> Unit) {
    val conv = model.session.conv
    var prompt by remember { mutableStateOf(conv.systemPrompt ?: model.config.systemPrompt) }
    var temperature by remember { mutableFloatStateOf(conv.temperature?.toFloat() ?: 0.8f) }
    ModalBottomSheet({
        val default = prompt == model.config.systemPrompt
        val now = model.session.conv
        if (now.systemPrompt != prompt.takeUnless { default }) model.change(now.copy(systemPrompt = prompt.takeUnless { default }))
        close()
    }, sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.verticalScroll(rememberScrollState()).navigationBarsPadding()) {
            SectionTitle("Personality")
            model.personalities.forEach { item ->
                ChoiceRow(item.name, conv.personality == item.id) { model.change(model.session.conv.copy(personality = item.id)) }
            }
            SectionTitle("Thinking")
            Row(Modifier.horizontalScroll(rememberScrollState()).padding(horizontal = 16.dp), Arrangement.spacedBy(8.dp)) {
                THINKING.forEach { (value, label) ->
                    FilterChip(conv.think == value, { model.change(model.session.conv.copy(think = value)) }, { Text(label) })
                }
            }
            SectionTitle("Creativity")
            SwitchRow("Set the temperature", "Otherwise the model’s own default is used", conv.temperature != null) {
                model.change(model.session.conv.copy(temperature = if (it) temperature.toDouble() else null))
            }
            if (conv.temperature != null) Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Slider(
                    temperature, { temperature = it }, Modifier.weight(1f), valueRange = 0f..2f, steps = 19,
                    onValueChangeFinished = {
                        val rounded = Math.round(temperature * 10) / 10.0
                        model.change(model.session.conv.copy(temperature = rounded))
                    },
                )
                Text("${Math.round(temperature * 10) / 10.0}", Modifier.padding(start = 12.dp))
            }
            SectionTitle("System prompt for this chat")
            OutlinedTextField(prompt, { prompt = it }, Modifier.fillMaxWidth().padding(16.dp), minLines = 3, maxLines = 8)
        }
    }
}
