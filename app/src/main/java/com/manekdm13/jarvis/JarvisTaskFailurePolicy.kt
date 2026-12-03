package com.manekdm13.jarvis

import java.io.IOException
import javax.net.ssl.SSLException

/**
 * Conservative retry policy for autonomous background work.
 *
 * Retry only failures that are plausibly transient. Configuration, validation,
 * authentication and TLS trust failures should surface immediately instead of
 * consuming repeated background attempts.
 */
internal object JarvisTaskFailurePolicy {
    fun isRetryable(error: Throwable): Boolean = when (error) {
        is AiGatewayHttpException -> error.isRetryable
        is SSLException -> false
        is IOException -> true
        else -> false
    }

    fun diagnostic(error: Throwable): String {
        val cause = when (error) {
            is AiGatewayHttpException -> "AI gateway HTTP ${error.statusCode}: ${error.message ?: "Request failed."}"
            is SSLException -> "Secure connection failed: ${error.message ?: "TLS certificate or handshake error."}"
            is IOException -> "Network communication failed: ${error.message ?: "I/O error."}"
            else -> "Task failed: ${error.message ?: error.javaClass.simpleName}"
        }
        val recovery = when (error) {
            is AiGatewayHttpException -> when (error.statusCode) {
                401, 403 -> "Check gateway access and server-side provider credentials."
                404, 405, 422 -> "Verify the gateway endpoint and request configuration."
                408, 425, 429 -> "Wait for the service or rate limit to recover, then retry."
                in 500..599 -> "The gateway or provider is unhealthy; retry after service recovery."
                else -> "Inspect the gateway response and request settings."
            }
            is SSLException -> "Check device date and time, network interception, and the gateway TLS certificate."
            is IOException -> "Check internet connectivity, DNS, and whether the gateway is reachable."
            else -> "Review the task input and diagnostic details before retrying."
        }
        return "$cause Suggested recovery: $recovery".take(1000)
    }
}
