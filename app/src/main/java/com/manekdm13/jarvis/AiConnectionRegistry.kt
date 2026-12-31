package com.manekdm13.jarvis

import java.net.HttpURLConnection

/**
 * Tracks active gateway requests so an Offline-only transition can terminate in-flight calls.
 * All operations are synchronized to close the race between checking policy and registering a
 * newly opened connection.
 */
internal class AiConnectionRegistry {
    private val lock = Any()
    private val activeConnections = mutableSetOf<HttpURLConnection>()

    fun open(
        connectionFactory: () -> HttpURLConnection,
        ensureAllowed: () -> Unit
    ): HttpURLConnection = synchronized(lock) {
        ensureAllowed()
        connectionFactory().also { activeConnections.add(it) }
    }

    fun release(connection: HttpURLConnection) = synchronized(lock) {
        activeConnections.remove(connection)
        runCatching { connection.disconnect() }
    }

    fun abortAll() = synchronized(lock) {
        activeConnections.toList().forEach { connection ->
            runCatching { connection.disconnect() }
        }
        activeConnections.clear()
    }

    fun activeCount(): Int = synchronized(lock) { activeConnections.size }
}

/** Shared registry so every JARVIS-owned gateway client is aborted on an offline-only transition. */
internal object AiNetworkConnections {
    val registry = AiConnectionRegistry()
}
