// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat

import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.BackHandler
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.darkColorScheme
import androidx.compose.material3.dynamicDarkColorScheme
import androidx.compose.material3.dynamicLightColorScheme
import androidx.compose.material3.lightColorScheme
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import io.github.josh_reimer.ollamachat.ui.ChatScreen
import io.github.josh_reimer.ollamachat.ui.SettingsScreen

class MainActivity : ComponentActivity() {
    private val model: ChatViewModel by viewModels()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent {
            val dark = isSystemInDarkTheme()
            val context = LocalContext.current
            val colors = when {
                Build.VERSION.SDK_INT >= 31 && dark -> dynamicDarkColorScheme(context)
                Build.VERSION.SDK_INT >= 31 -> dynamicLightColorScheme(context)
                dark -> darkColorScheme(primary = Color(0xFF99C1F1))
                else -> lightColorScheme(primary = Color(0xFF1A5FB4))
            }
            MaterialTheme(colorScheme = colors) {
                Surface {
                    var settings by rememberSaveable { mutableStateOf(false) }
                    val close = {
                        settings = false
                        model.refresh()
                    }
                    if (settings) {
                        BackHandler(onBack = close)
                        SettingsScreen(model, close)
                    } else {
                        ChatScreen(model) { settings = true }
                    }
                }
            }
        }
    }
}
