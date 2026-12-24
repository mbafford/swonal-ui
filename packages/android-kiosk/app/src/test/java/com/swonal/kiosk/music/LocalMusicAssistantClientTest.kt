package com.swonal.kiosk.music

import kotlinx.coroutines.runBlocking
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.jupiter.api.AfterEach
import org.junit.jupiter.api.Assertions.assertEquals
import org.junit.jupiter.api.Assertions.assertNull
import org.junit.jupiter.api.Assertions.assertTrue
import org.junit.jupiter.api.Test

class LocalMusicAssistantClientTest {
    private val daemon = MockWebServer().apply { start() }
    private val base = "http://127.0.0.1:${daemon.port}"
    private val client = LocalMusicAssistantClient { "$base/" }

    @AfterEach
    fun tearDown() = daemon.shutdown()

    @Test
    fun `reads the track and makes the artwork path absolute`() = runBlocking {
        daemon.enqueue(
            MockResponse().setBody(
                """{"configured":true,"available":true,"active":true,"is_playing":true,"title":"Song","artist":"Band","album":"Record",
                   "position_ms":12000,"duration_ms":200500,"artwork":"/api/music/artwork?id=1"}"""
            )
        )
        val track = client.nowPlaying()!!
        assertEquals("Song", track.title)
        assertTrue(track.isPlaying)
        assertEquals(200_500L, track.durationMs)
        assertEquals("$base/api/music/artwork?id=1", track.artwork)
    }

    @Test
    fun `not set up, or a daemon without the route, is null`() = runBlocking {
        daemon.enqueue(MockResponse().setBody("""{"configured":false,"active":false}"""))
        assertNull(client.nowPlaying())
        daemon.enqueue(MockResponse().setResponseCode(404))
        assertNull(client.nowPlaying())
    }

    @Test
    fun `set up with nothing playing is kept, so the bar can offer play`() = runBlocking {
        daemon.enqueue(MockResponse().setBody("""{"configured":true,"available":true,"only_source":true,"active":false}"""))
        val idle = client.nowPlaying()!!
        assertTrue(idle.available && idle.onlySource && !idle.active)
    }

    @Test
    fun `control sends the action and reports a refusal`() = runBlocking {
        daemon.enqueue(MockResponse().setBody("""{"configured":true,"active":true,"title":"Next"}"""))
        assertEquals("Next", client.control("next").getOrThrow()?.title)
        assertEquals("""{"action":"next"}""", daemon.takeRequest().body.readUtf8())
        daemon.enqueue(MockResponse().setResponseCode(502))
        assertTrue(client.control("next").isFailure)
    }
}
