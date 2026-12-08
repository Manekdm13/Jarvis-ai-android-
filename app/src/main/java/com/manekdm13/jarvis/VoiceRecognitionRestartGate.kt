package com.manekdm13.jarvis

/**
 * Serializes SpeechRecognizer restarts after final results and recoverable errors.
 * A stopped session invalidates any delayed restart before it can touch the recognizer.
 */
internal class VoiceRecognitionRestartGate {
    private var active = false
    private var restartPending = false

    val isActive: Boolean
        @Synchronized get() = active

    @Synchronized
    fun activate() {
        active = true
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

    /** Clears a delayed restart when the microphone cannot currently be used. */
    @Synchronized
    fun cancelRestart(): Boolean {
        val wasPending = restartPending
        restartPending = false
        return wasPending
    }

    @Synchronized
    fun deactivate() {
        active = false
        restartPending = false
    }
}
