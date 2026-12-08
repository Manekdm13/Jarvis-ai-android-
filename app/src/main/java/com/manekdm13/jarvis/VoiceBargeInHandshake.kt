package com.manekdm13.jarvis

/**
 * Coordinates the wake-word-to-ASR handoff.
 *
 * Recognition may start only after the Activity confirms that assistant playback
 * has stopped. A timeout is a deferral, never an implicit acknowledgement.
 */
internal class VoiceBargeInHandshake {
    private var pending = false

    @Synchronized
    fun request() {
        pending = true
    }

    @Synchronized
    fun acknowledgePlaybackStopped(): Boolean {
        if (!pending) return false
        pending = false
        return true
    }

    @Synchronized
    fun deferAfterTimeout(): Boolean {
        if (!pending) return false
        pending = false
        return true
    }

    @Synchronized
    fun cancel() {
        pending = false
    }

    @Synchronized
    fun isPending(): Boolean = pending
}
