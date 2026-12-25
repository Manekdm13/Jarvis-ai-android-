package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLConnection
import java.net.URLStreamHandler

class AiGatewayClientResponseLimitTest {
    @Test
    fun readsResponseWithinConfiguredByteLimit() {
        val body = """{"ok":true,"tool":"marketplace.peopleperhour.proposals.submit"}"""
        assertEquals(
            body,
            readBoundedGatewayResponse(ByteArrayInputStream(body.toByteArray(Charsets.UTF_8)), 256)
        )
    }

    @Test
    fun rejectsResponseThatExceedsConfiguredByteLimit() {
        val body = "x".repeat(65)
        assertThrows(IllegalStateException::class.java) {
            readBoundedGatewayResponse(ByteArrayInputStream(body.toByteArray(Charsets.UTF_8)), 64)
        }
    }

    @Test
    fun rejectsMalformedUtf8ResponseInsteadOfReplacingBytes() {
        val malformed = byteArrayOf(0xC3.toByte(), 0x28)
        assertThrows(IllegalStateException::class.java) {
            readBoundedGatewayResponse(ByteArrayInputStream(malformed), 64)
        }
    }

    @Test
    fun acceptsEmptyResponseStream() {
        assertEquals("", readBoundedGatewayResponse(null, 64))
    }
    @Test
    fun signedGatewayConnectionDoesNotFollowRedirects() {
        val url = URL(null, "https://jarvis.invalid/signed", object : URLStreamHandler() {
            override fun openConnection(url: URL): URLConnection = FakeHttpURLConnection(url)
        })
        val connection = openNoRedirectGatewayConnection(url)
        try {
            assertFalse("Signed gateway requests must never follow redirects.", connection.instanceFollowRedirects)
        } finally {
            connection.disconnect()
        }
    }

    private class FakeHttpURLConnection(url: URL) : HttpURLConnection(url) {
        override fun disconnect() = Unit
        override fun usingProxy(): Boolean = false
        override fun connect() { connected = true }
    }

}
