package com.swonal.kiosk.music

import com.swonal.kiosk.model.MusicAssistantNowPlaying
import com.swonal.kiosk.model.SwonalJson
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.buildJsonObject
import kotlinx.serialization.json.put
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

/**
 * Track details and transport for Music Assistant playing on this Tonal. Talks only to the local
 * daemon, which runs the player and relays to the server, so the kiosk needs no server address.
 */
class LocalMusicAssistantClient(private val daemonBaseUrl: () -> String) {
    // The daemon gives the server 2 s, and a pause asks it twice more.
    private val client = OkHttpClient.Builder()
        .connectTimeout(500, TimeUnit.MILLISECONDS)
        .readTimeout(7, TimeUnit.SECONDS)
        .build()

    private fun base(): String = daemonBaseUrl().trimEnd('/')

    /** Null when Music Assistant isn't set up, or the daemon (or an older one) doesn't answer. */
    suspend fun nowPlaying(): MusicAssistantNowPlaying? =
        request(Request.Builder().url("${base()}/api/music/now-playing").get().build()).getOrNull()

    /** [action] is play (also restarts a stopped queue), pause, next or previous. Fails if the server didn't take it. */
    suspend fun control(action: String): Result<MusicAssistantNowPlaying?> {
        val body = SwonalJson.encodeToString(buildJsonObject { put("action", action) })
            .toRequestBody("application/json".toMediaType())
        return request(Request.Builder().url("${base()}/api/music/control").post(body).build())
    }

    private suspend fun request(req: Request): Result<MusicAssistantNowPlaying?> = withContext(Dispatchers.IO) {
        runCatching {
            client.newCall(req).execute().use { resp ->
                check(resp.isSuccessful) { "Music Assistant didn't respond" }
                val state = SwonalJson.decodeFromString<MusicAssistantNowPlaying>(resp.body?.string().orEmpty())
                state.takeIf { it.configured }?.copy(artwork = state.artwork?.let { base() + it })
            }
        }
    }
}
