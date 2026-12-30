package com.manekdm13.jarvis

import java.net.HttpURLConnection
import java.net.URL

/**
 * Creates an HTTP connection that never follows redirects automatically.
 *
 * Authenticated requests must not forward signed headers or request bodies to
 * a redirect target. Callers remain responsible for HTTPS URL validation,
 * authentication, timeouts, response limits, and disconnecting the connection.
 */
internal object JarvisHttpConnectionPolicy {
    fun openNoRedirect(url: URL): HttpURLConnection {
        val connection = url.openConnection() as? HttpURLConnection
            ?: throw IllegalArgumentException("Only HTTP(S) connections are supported.")
        connection.instanceFollowRedirects = false
        return connection
    }
}
