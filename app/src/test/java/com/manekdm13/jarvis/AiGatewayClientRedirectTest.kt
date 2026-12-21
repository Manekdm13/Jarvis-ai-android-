package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertSame
import org.junit.Test
import java.net.HttpURLConnection
import java.net.URL
import java.net.URLConnection
import java.net.URLStreamHandler

class AiGatewayClientRedirectTest {
    private class RecordingConnection(url: URL) : HttpURLConnection(url) {
        override fun disconnect() = Unit
        override fun usingProxy(): Boolean = false
        override fun connect() = Unit
    }

    @Test
    fun gatewayConnectionsNeverAutomaticallyFollowRedirects() {
        val expected = RecordingConnection(URL("https://gateway.example"))
        val gatewayUrl = URL(
            null,
            "https://gateway.example",
            object : URLStreamHandler() {
                override fun openConnection(url: URL): URLConnection = expected
            }
        )

        val actual = openJarvisGatewayConnection(gatewayUrl)

        assertSame(expected, actual)
        assertFalse(actual.instanceFollowRedirects)
    }
}
