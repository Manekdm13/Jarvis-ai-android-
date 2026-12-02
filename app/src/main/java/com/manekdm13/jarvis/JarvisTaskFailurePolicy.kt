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

    fun diagnostic(error: Throwable): String = when (error) {
        is AiGatewayHttpException ->
            "AI gateway HTTP ${error.statusCode}: ${error.message ?: "Request failed."}"
        is SSLException ->
            "Secure connection failed: ${error.message ?: "TLS certificate or handshake error."}"
        is IOException ->
            "Network communication failed: ${error.message ?: "I/O error."}"
        else ->
            "Task failed: ${error.message ?: error.javaClass.simpleName}"
    }.take(1000)
}
