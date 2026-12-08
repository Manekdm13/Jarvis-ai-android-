package com.manekdm13.jarvis

/**
 * Bounded retry schedule for recoverable SpeechRecognizer failures.
 *
 * Consecutive provider/network failures back off instead of restarting the
 * microphone service in a tight loop. A successful ready callback resets the
 * sequence so ordinary next-turn latency remains low.
 */
internal class VoiceRecognitionRetryPolicy(
    private val initialDelayMs: Long = 500L,
    private val maxDelayMs: Long = 8_000L
) {
    private var consecutiveFailures = 0

    init {
        require(initialDelayMs > 0L) { "initialDelayMs must be positive" }
        require(maxDelayMs >= initialDelayMs) { "maxDelayMs must be at least initialDelayMs" }
    }

    @Synchronized
    fun nextDelayMs(): Long {
        val multiplier = 1L shl consecutiveFailures.coerceAtMost(20)
        val delay = if (initialDelayMs > maxDelayMs / multiplier) {
            maxDelayMs
        } else {
            (initialDelayMs * multiplier).coerceAtMost(maxDelayMs)
        }
        if (delay < maxDelayMs) consecutiveFailures++
        return delay
    }

    @Synchronized
    fun reset() {
        consecutiveFailures = 0
    }
}
