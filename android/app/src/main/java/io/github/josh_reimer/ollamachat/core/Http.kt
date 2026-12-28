// SPDX-License-Identifier: GPL-3.0-or-later
package io.github.josh_reimer.ollamachat.core

import java.io.IOException
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.channels.awaitClose
import kotlinx.coroutines.channels.trySendBlocking
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.callbackFlow
import kotlinx.coroutines.flow.toList
import kotlinx.coroutines.launch
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import okhttp3.Response
import org.json.JSONException
import org.json.JSONObject

/** [status] is 0 when the server could not be reached. */
class NetError(message: String, val status: Int = 0) : Exception(message)

class Http {
    private val quick = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS).readTimeout(30, TimeUnit.SECONDS).build()

    // Loading a large local model can take minutes before the first byte.
    private val slow = quick.newBuilder().readTimeout(15, TimeUnit.MINUTES).build()

    /** Send a request and emit the response line by line. A body makes it a POST. */
    fun lines(url: String, body: JSONObject? = null, key: String = "", patient: Boolean = true): Flow<String> =
        callbackFlow {
            val request = try {
                Request.Builder().url(url).apply {
                    if (key.isNotEmpty()) header("Authorization", "Bearer $key")
                }
            } catch (_: IllegalArgumentException) {
                // Not the original text, which could quote the key.
                throw NetError("Invalid address or API key")
            }
            val client = if (patient) slow else quick
            var call: okhttp3.Call? = null
            val placed = Any()
            var cancelled = false
            launch(Dispatchers.IO) {
                try {
                    if (body != null) request.post(body.toString().toRequestBody(JSON))
                    val active = client.newCall(request.build())
                    synchronized(placed) {
                        if (cancelled) return@launch
                        call = active
                    }
                    active.execute().use { response ->
                        if (!response.isSuccessful) throw NetError(errorText(response), response.code)
                        val source = response.body.source()
                        while (true) {
                            val line = source.readUtf8Line() ?: break
                            if (trySendBlocking(line).isFailure) break
                        }
                    }
                    close()
                } catch (error: NetError) {
                    close(error)
                } catch (error: IOException) {
                    close(NetError(error.message ?: error.javaClass.simpleName))
                }
            }
            // Dropping the connection makes the server stop generating.
            awaitClose {
                synchronized(placed) {
                    cancelled = true
                    call?.cancel()
                }
            }
        }

    suspend fun json(url: String, body: JSONObject? = null, key: String = ""): JSONObject =
        try {
            JSONObject(lines(url, body, key, patient = false).toList().joinToString("\n"))
        } catch (_: JSONException) {
            throw NetError("The server sent an invalid response")
        }

    private fun errorText(response: Response): String {
        val fallback = "HTTP ${response.code} ${response.message}".trim()
        return try {
            val error = JSONObject(response.body.string()).opt("error")
            (if (error is JSONObject) error.optString("message") else error?.toString())
                .orEmpty().ifEmpty { fallback }
        } catch (_: JSONException) {
            fallback
        }
    }

    private companion object {
        val JSON = "application/json".toMediaType()
    }
}
