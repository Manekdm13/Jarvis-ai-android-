package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoicePlaybackGenerationGateTest {
    @Test
    fun newerReplyInvalidatesOlderSynthesis() {
        val gate = VoicePlaybackGenerationGate()
        val first = gate.begin()
        val second = gate.begin()

        assertFalse(gate.isCurrent(first))
        assertTrue(gate.isCurrent(second))
    }

    @Test
    fun bargeInInvalidatesPendingPlaybackStart() {
        val gate = VoicePlaybackGenerationGate()
        val pendingReply = gate.begin()
        gate.invalidate()
        var playbackStarted = false

        val accepted = gate.runIfCurrent(pendingReply) { playbackStarted = true }

        assertFalse(accepted)
        assertFalse(playbackStarted)
    }

    @Test
    fun currentReplyCanClaimPlaybackOwnership() {
        val gate = VoicePlaybackGenerationGate()
        val currentReply = gate.begin()
        var playbackStarted = false

        val accepted = gate.runIfCurrent(currentReply) { playbackStarted = true }

        assertTrue(accepted)
        assertTrue(playbackStarted)
    }

    @Test
    fun rapidRepeatedBargeInsKeepEveryOlderPlaybackInvalidated() {
        val gate = VoicePlaybackGenerationGate()
        val cloudReply = gate.begin()
        gate.invalidate()
        val localFallbackReply = gate.begin()
        gate.invalidate()
        gate.invalidate()

        assertFalse(gate.isCurrent(cloudReply))
        assertFalse(gate.isCurrent(localFallbackReply))
    }

    @Test
    fun latePlaybackCompletionCannotReclaimAudioAfterBargeIn() {
        val gate = VoicePlaybackGenerationGate()
        val speakingReply = gate.begin()
        gate.invalidate()
        var completionResumedListening = false

        val accepted = gate.runIfCurrent(speakingReply) {
            completionResumedListening = true
        }

        assertFalse(accepted)
        assertFalse(completionResumedListening)
    }

    @Test
    fun invalidationPreventsDelayedCloudSynthesisFromStartingPlayback() {
        val gate = VoicePlaybackGenerationGate()
        val synthesisRequest = gate.begin()
        gate.invalidate()
        var cloudAudioTrackClaimed = false

        val claimed = gate.runIfCurrent(synthesisRequest) {
            cloudAudioTrackClaimed = true
        }

        assertFalse(claimed)
        assertFalse(cloudAudioTrackClaimed)
    }
}
