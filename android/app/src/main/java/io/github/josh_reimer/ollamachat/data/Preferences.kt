// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.data

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import androidx.core.content.edit
import io.github.josh_reimer.ollamachat.core.Config
import java.security.GeneralSecurityException
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** Stores the settings. API keys are encrypted with a key that cannot leave the device. */
class Preferences(context: Context) {
    private val prefs = context.getSharedPreferences("settings", Context.MODE_PRIVATE)

    fun load(): Config {
        val d = Config()
        return Config(
            cloudEnabled = prefs.getBoolean("cloud-enabled", d.cloudEnabled),
            cloudKey = secret("cloud-key"),
            ollamaEnabled = prefs.getBoolean("ollama-enabled", d.ollamaEnabled),
            ollamaUrl = text("ollama-url", d.ollamaUrl),
            lmEnabled = prefs.getBoolean("lmstudio-enabled", d.lmEnabled),
            lmUrl = text("lmstudio-url", d.lmUrl),
            lmKey = secret("lmstudio-key"),
            lastProvider = text("last-provider", d.lastProvider),
            lastModel = text("last-model", d.lastModel),
            systemPrompt = text("system-prompt", d.systemPrompt),
            includeDate = prefs.getBoolean("include-date", d.includeDate),
            autoTitle = prefs.getBoolean("auto-title", d.autoTitle),
            contextLength = prefs.getInt("context-length", d.contextLength),
            toolsByDefault = prefs.getBoolean("tools-by-default", d.toolsByDefault),
            disabledTools = prefs.getStringSet("disabled-tools", d.disabledTools).orEmpty().toSet(),
            searchProvider = text("search-provider", d.searchProvider),
            searxngUrl = text("searxng-url", d.searxngUrl),
            maxToolRounds = prefs.getInt("max-tool-rounds", d.maxToolRounds),
            memoryEnabled = prefs.getBoolean("memory-enabled", d.memoryEnabled),
            memoryTools = prefs.getBoolean("memory-tools", d.memoryTools),
        )
    }

    /** Save [config]. Keys are only encrypted again when they differ from [old]. */
    fun save(config: Config, old: Config) = prefs.edit {
        putBoolean("cloud-enabled", config.cloudEnabled)
        if (config.cloudKey != old.cloudKey) putString("cloud-key", encrypt(config.cloudKey))
        putBoolean("ollama-enabled", config.ollamaEnabled)
        putString("ollama-url", config.ollamaUrl)
        putBoolean("lmstudio-enabled", config.lmEnabled)
        putString("lmstudio-url", config.lmUrl)
        if (config.lmKey != old.lmKey) putString("lmstudio-key", encrypt(config.lmKey))
        putString("last-provider", config.lastProvider)
        putString("last-model", config.lastModel)
        putString("system-prompt", config.systemPrompt)
        putBoolean("include-date", config.includeDate)
        putBoolean("auto-title", config.autoTitle)
        putInt("context-length", config.contextLength)
        putBoolean("tools-by-default", config.toolsByDefault)
        putStringSet("disabled-tools", config.disabledTools)
        putString("search-provider", config.searchProvider)
        putString("searxng-url", config.searxngUrl)
        putInt("max-tool-rounds", config.maxToolRounds)
        putBoolean("memory-enabled", config.memoryEnabled)
        putBoolean("memory-tools", config.memoryTools)
    }

    private fun text(name: String, default: String) = prefs.getString(name, null) ?: default

    private fun masterKey(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(ALIAS, null) as? SecretKey)?.let { return it }
        val purposes = KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(
                KeyGenParameterSpec.Builder(ALIAS, purposes)
                    .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                    .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build()
            )
            generateKey()
        }
    }

    private fun encrypt(value: String): String {
        if (value.isEmpty()) return ""
        val cipher = Cipher.getInstance(CIPHER).apply { init(Cipher.ENCRYPT_MODE, masterKey()) }
        return Base64.encodeToString(cipher.iv + cipher.doFinal(value.toByteArray()), Base64.NO_WRAP)
    }

    private fun secret(name: String): String {
        val stored = text(name, "")
        if (stored.isEmpty()) return ""
        return try {
            val bytes = Base64.decode(stored, Base64.NO_WRAP)
            val cipher = Cipher.getInstance(CIPHER)
            cipher.init(Cipher.DECRYPT_MODE, masterKey(), GCMParameterSpec(128, bytes, 0, IV_SIZE))
            String(cipher.doFinal(bytes, IV_SIZE, bytes.size - IV_SIZE))
        } catch (_: GeneralSecurityException) {
            "" // the device lost its key, so the API key has to be entered again
        }
    }

    private companion object {
        const val ALIAS = "api-keys"
        const val CIPHER = "AES/GCM/NoPadding"
        const val IV_SIZE = 12
    }
}
