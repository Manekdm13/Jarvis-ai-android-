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
        ensureAllowed: () -> Unit,
        configure: (HttpURLConnection) -> Unit = {}
    ): HttpURLConnection = synchronized(lock) {
        ensureAllowed()
        val connection = connectionFactory()
        try {
            // Never allow HttpURLConnection to forward signed headers or request
            // bodies to an unvalidated redirect target. Callers that need redirects
            // must validate each hop explicitly before opening the next connection.
            configure(connection)
            // Enforce the registry invariant after caller configuration; no
            // authenticated caller may re-enable automatic redirect forwarding.
            connection.instanceFollowRedirects = false
            // Recheck while holding the same lock used by abortAll(). If policy changes
            // after this point, abortAll() cannot miss the newly registered connection.
            ensureAllowed()
            activeConnections.add(connection)
            connection
        } catch (error: Throwable) {
            runCatching { connection.disconnect() }
            throw error
        }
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
