package com.manekdm13.jarvis

/**
 * Invalidates speech synthesis/playback work when a newer reply or a barge-in
 * supersedes it. The guarded action is intentionally short (state assignment
 * only), so invalidation cannot race between the check and resource ownership.
 */
internal class VoicePlaybackGenerationGate {
    private val lock = Any()
    private var generation = 0L

    fun begin(): Long = synchronized(lock) {
        generation += 1
        generation
    }

    fun invalidate(): Long = synchronized(lock) {
        generation += 1
        generation
    }

    fun isCurrent(token: Long): Boolean = synchronized(lock) {
        token == generation
    }

    fun runIfCurrent(token: Long, action: () -> Unit): Boolean = synchronized(lock) {
        if (token != generation) return@synchronized false
        action()
        true
    }
}
