package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceBargeInHandshakeTest {
    @Test
    fun acknowledgementAllowsExactlyOneRecognitionHandoff() {
        val handshake = VoiceBargeInHandshake()
        handshake.request()

        assertTrue(handshake.acknowledgePlaybackStopped())
        assertFalse(handshake.acknowledgePlaybackStopped())
        assertFalse(handshake.isPending())
    }

    @Test
    fun timeoutDefersInsteadOfAcknowledgingPlaybackStop() {
        val handshake = VoiceBargeInHandshake()
        handshake.request()

        assertTrue(handshake.deferAfterTimeout())
        assertFalse(handshake.acknowledgePlaybackStopped())
        assertFalse(handshake.isPending())
    }

    @Test
    fun timeoutWithoutPendingWakePhraseDoesNothing() {
        val handshake = VoiceBargeInHandshake()

        assertFalse(handshake.deferAfterTimeout())
        assertFalse(handshake.acknowledgePlaybackStopped())
    }

    @Test
    fun cancellationPreventsLateAcknowledgement() {
        val handshake = VoiceBargeInHandshake()
        handshake.request()
        handshake.cancel()

        assertFalse(handshake.acknowledgePlaybackStopped())
        assertFalse(handshake.isPending())
    }
}
