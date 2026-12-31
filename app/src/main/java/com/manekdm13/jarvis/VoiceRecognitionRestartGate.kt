package com.manekdm13.jarvis

/**
 * Serializes SpeechRecognizer restarts after final results and recoverable errors.
 * A stopped session invalidates delayed restarts; consecutive failures are bounded
 * with exponential backoff so a broken recognizer cannot spin forever.
 */
internal class VoiceRecognitionRestartGate {
    private var active = false
    private var restartPending = false
    private var consecutiveFailures = 0

    val isActive: Boolean
        @Synchronized get() = active

    @Synchronized
    fun activate() {
        active = true
        restartPending = false
        consecutiveFailures = 0
    }

    /** Returns true only for the first pending restart in an active session. */
    @Synchronized
    fun requestRestart(): Boolean {
        if (!active || restartPending) return false
        restartPending = true
        return true
    }

    /** Consumes exactly one scheduled restart, and only while the session is active. */
    @Synchronized
    fun consumeRestart(): Boolean {
        if (!active || !restartPending) {
            restartPending = false
            return false
        }
        restartPending = false
        return true
    }

    /** Returns a bounded exponential retry delay, or null after the retry budget is exhausted. */
    @Synchronized
    fun nextRetryDelayMs(): Long? {
        if (!active) return null
        consecutiveFailures++
        if (consecutiveFailures > MAX_CONSECUTIVE_FAILURES) return null
        val exponent = consecutiveFailures - 1
        return minOf(INITIAL_RETRY_DELAY_MS * (1L shl exponent), MAX_RETRY_DELAY_MS)
    }

    /** Speech activity or a successful result proves recovery and resets the retry budget. */
    @Synchronized
    fun markHealthy() {
        consecutiveFailures = 0
    }

    @Synchronized
    fun deactivate() {
        active = false
        restartPending = false
        consecutiveFailures = 0
    }

    companion object {
        private const val MAX_CONSECUTIVE_FAILURES = 5
        private const val INITIAL_RETRY_DELAY_MS = 650L
        private const val MAX_RETRY_DELAY_MS = 8_000L
    }
}
