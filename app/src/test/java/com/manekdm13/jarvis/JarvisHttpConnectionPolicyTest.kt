package com.manekdm13.jarvis

import java.net.ServerSocket
import java.net.URL
import java.util.concurrent.atomic.AtomicReference
import kotlin.concurrent.thread
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisHttpConnectionPolicyTest {
    @Test
    fun redirectResponseIsReturnedWithoutFollowingLocation() {
        ServerSocket(0).use { server ->
            val requestLine = AtomicReference<String?>()
            val serverThread = thread(start = true, name = "jarvis-redirect-test-server") {
                server.accept().use { socket ->
                    socket.soTimeout = 3_000
                    val reader = socket.getInputStream().bufferedReader(Charsets.US_ASCII)
                    requestLine.set(reader.readLine())
                    while (reader.readLine()?.isNotEmpty() == true) {
                        // Consume request headers before writing the response.
                    }
                    val response = (
                        "HTTP/1.1 302 Found\r\n" +
                            "Location: http://127.0.0.1:${server.localPort}/redirected\r\n" +
                            "Content-Length: 0\r\n" +
                            "Connection: close\r\n\r\n"
                        ).toByteArray(Charsets.US_ASCII)
                    socket.getOutputStream().apply {
                        write(response)
                        flush()
                    }
                }
            }

            val connection = JarvisHttpConnectionPolicy.openNoRedirect(
                URL("http://127.0.0.1:${server.localPort}/start")
            )
            try {
                assertFalse(connection.instanceFollowRedirects)
                assertEquals(302, connection.responseCode)
                assertTrue(requestLine.get()?.startsWith("GET /start HTTP/1.1") == true)
            } finally {
                connection.disconnect()
                serverThread.join(3_000)
                assertFalse("Redirect test server must terminate.", serverThread.isAlive)
            }
        }
    }
}
