package com.manekdm13.jarvis

import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.net.URL
import java.util.Collections
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisHttpConnectionPolicyTest {
    @Test
    fun redirectResponseIsReturnedWithoutFollowingLocation() {
        ServerSocket(0).use { server ->
            server.soTimeout = 500
            val requestLines = Collections.synchronizedList(mutableListOf<String>())
            val serverThread = thread(start = true, name = "jarvis-redirect-test-server") {
                repeat(2) { requestIndex ->
                    val socket = try {
                        server.accept()
                    } catch (_: SocketTimeoutException) {
                        return@thread
                    }
                    socket.use {
                        it.soTimeout = 3_000
                        val reader = it.getInputStream().bufferedReader(Charsets.US_ASCII)
                        requestLines += reader.readLine().orEmpty()
                        while (reader.readLine()?.isNotEmpty() == true) {
                            // Consume request headers before writing the response.
                        }
                        val response = if (requestIndex == 0) {
                            "HTTP/1.1 302 Found\\r\\n" +
                                "Location: http://127.0.0.1:${server.localPort}/redirected\\r\\n" +
                                "Content-Length: 0\\r\\n" +
                                "Connection: close\\r\\n\\r\\n"
                        } else {
                            "HTTP/1.1 200 OK\\r\\n" +
                                "Content-Length: 0\\r\\n" +
                                "Connection: close\\r\\n\\r\\n"
                        }
                        it.getOutputStream().apply {
                            write(response.toByteArray(Charsets.US_ASCII))
                            flush()
                        }
                    }
                }
            }

            val connection = JarvisHttpConnectionPolicy.openNoRedirect(
                URL("http://127.0.0.1:${server.localPort}/start")
            )
            try {
                assertFalse(connection.instanceFollowRedirects)
                assertEquals(302, connection.responseCode)
                assertEquals(listOf("GET /start HTTP/1.1"), requestLines.toList())
                assertTrue("The redirect target must not be requested.", requestLines.none { it.contains("/redirected") })
            } finally {
                connection.disconnect()
                serverThread.join(3_000)
                assertFalse("Redirect test server must terminate.", serverThread.isAlive)
            }
        }
    }
}
