// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import io.github.josh_reimer.ollamachat.BuildConfig
import io.github.josh_reimer.ollamachat.ChatViewModel
import io.github.josh_reimer.ollamachat.core.Personality
import io.github.josh_reimer.ollamachat.core.builtinPersonalities

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(model: ChatViewModel, close: () -> Unit) {
    val config = model.config
    var addingMemory by remember { mutableStateOf(false) }
    var personality by remember { mutableStateOf<Personality?>(null) }
    Scaffold(topBar = {
        TopAppBar({ Text("Settings") }, navigationIcon = {
            IconButton(close) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "Back") }
        })
    }) { padding ->
        Column(Modifier.padding(padding).imePadding().verticalScroll(rememberScrollState())) {
            SectionTitle("Services")
            SwitchRow("Ollama Cloud", "Needs an API key from ollama.com", config.cloudEnabled) {
                model.update(model.config.copy(cloudEnabled = it))
            }
            if (config.cloudEnabled) Field("API key", config.cloudKey, KeyboardType.Password) {
                model.update(model.config.copy(cloudKey = it.trim()))
            }
            SwitchRow("Ollama server", "On a computer in your network", config.ollamaEnabled) {
                model.update(model.config.copy(ollamaEnabled = it))
            }
            if (config.ollamaEnabled) {
                Field("Address, such as 192.168.1.20:11434", config.ollamaUrl, KeyboardType.Uri) {
                    model.update(model.config.copy(ollamaUrl = it))
                }
                Note("Ollama only accepts other devices when it is started with OLLAMA_HOST=0.0.0.0.")
            }
            SwitchRow("LM Studio", "Or any server with an OpenAI-style API", config.lmEnabled) {
                model.update(model.config.copy(lmEnabled = it))
            }
            if (config.lmEnabled) {
                Field("Address, such as 192.168.1.20:1234", config.lmUrl, KeyboardType.Uri) {
                    model.update(model.config.copy(lmUrl = it))
                }
                Field("API key (optional)", config.lmKey, KeyboardType.Password) { model.update(model.config.copy(lmKey = it.trim())) }
            }

            SectionTitle("Chats")
            Field("Default system prompt", config.systemPrompt, lines = 6) { model.update(model.config.copy(systemPrompt = it)) }
            SwitchRow("Tell the model the date", "", config.includeDate) { model.update(model.config.copy(includeDate = it)) }
            SwitchRow("Name chats automatically", "Asks the model for a title", config.autoTitle) {
                model.update(model.config.copy(autoTitle = it))
            }
            NumberField("Context length for Ollama servers", config.contextLength, 1024..1048576) {
                model.update(model.config.copy(contextLength = it))
            }

            SectionTitle("Tools")
            SwitchRow("Turn on tools in new chats", "", config.toolsByDefault) { model.update(model.config.copy(toolsByDefault = it)) }
            for (tool in model.toolbox.builtin) {
                val missing = model.toolbox.missing(tool.name)
                SwitchRow(tool.title, missing.ifEmpty { tool.subtitle }, tool.name !in config.disabledTools) { on ->
                    val disabled = model.config.disabledTools
                    model.update(model.config.copy(disabledTools = if (on) disabled - tool.name else disabled + tool.name))
                }
            }
            NumberField("Most tool steps in one reply", config.maxToolRounds, 1..50) {
                model.update(model.config.copy(maxToolRounds = it))
            }
            SectionTitle("Web search service")
            ChoiceRow("Ollama", config.searchProvider == "ollama") { model.update(model.config.copy(searchProvider = "ollama")) }
            ChoiceRow("SearXNG server", config.searchProvider == "searxng") { model.update(model.config.copy(searchProvider = "searxng")) }
            if (config.searchProvider == "searxng") {
                Field("SearXNG address", config.searxngUrl, KeyboardType.Uri) { model.update(model.config.copy(searxngUrl = it)) }
                Note("Its settings.yml must list json under search: formats:")
            }

            SectionTitle("Memory")
            SwitchRow("Use memories", "Saved facts are sent to whichever model you use", config.memoryEnabled) {
                model.update(model.config.copy(memoryEnabled = it))
            }
            SwitchRow("Let models save memories", "", config.memoryTools, config.memoryEnabled) {
                model.update(model.config.copy(memoryTools = it))
            }
            for (memory in model.memories) Entry(memory.content, "Delete memory", null) { model.deleteMemory(memory) }
            TextButton({ addingMemory = true }, Modifier.padding(horizontal = 8.dp)) { Text("Add a memory") }

            SectionTitle("Your personalities")
            for (item in model.personalities.drop(builtinPersonalities.size)) {
                Entry(item.name, "Delete ${item.name}", { personality = item }) { model.deletePersonality(item) }
            }
            TextButton({ personality = Personality("", "", "") }, Modifier.padding(horizontal = 8.dp)) { Text("Add a personality") }

            Note("Ollama Chat ${BuildConfig.VERSION_NAME}. Licensed under GPL-3.0-or-later. Not affiliated with Ollama or LM Studio.")
        }
    }
    if (addingMemory) TextDialog("Add a memory", listOf("Fact" to ""), { addingMemory = false }) { model.addMemory(it.first()) }
    personality?.let { item ->
        TextDialog(
            if (item.id.isEmpty()) "Add a personality" else "Edit personality",
            listOf("Name" to item.name, "Instructions" to item.prompt), { personality = null },
        ) { (name, prompt) -> model.savePersonality(Personality(item.id, name.trim(), prompt.trim())) }
    }
}

@Composable
private fun Field(label: String, value: String, type: KeyboardType = KeyboardType.Text, lines: Int = 1, onChange: (String) -> Unit) {
    var text by remember { mutableStateOf(value) }
    OutlinedTextField(
        text, { text = it; onChange(it) }, Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
        label = { Text(label) }, singleLine = lines == 1, maxLines = lines, keyboardOptions = KeyboardOptions(keyboardType = type),
        visualTransformation = if (type == KeyboardType.Password) PasswordVisualTransformation() else VisualTransformation.None,
    )
}

/** Only numbers in [range] are saved. */
@Composable
private fun NumberField(label: String, value: Int, range: IntRange, onChange: (Int) -> Unit) {
    var text by rememberSaveable { mutableStateOf(value.toString()) }
    val valid = text.toIntOrNull()?.let { it in range } == true
    OutlinedTextField(
        text, { typed -> text = typed; typed.toIntOrNull()?.takeIf { it in range }?.let(onChange) },
        Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 4.dp),
        label = { Text(label) }, singleLine = true, isError = !valid,
        supportingText = if (valid) null else ({ Text("${range.first} to ${range.last}") }),
        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
    )
}

@Composable
private fun Entry(text: String, deleteLabel: String, onClick: (() -> Unit)?, onDelete: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().then(if (onClick != null) Modifier.clickable(onClick = onClick) else Modifier).padding(start = 16.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(text, Modifier.weight(1f))
        IconButton(onDelete) { Icon(Icons.Default.Delete, deleteLabel) }
    }
}

@Composable
private fun Note(text: String) {
    Text(
        text, Modifier.padding(horizontal = 16.dp, vertical = 8.dp),
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}
