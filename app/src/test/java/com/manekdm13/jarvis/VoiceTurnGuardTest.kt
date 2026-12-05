package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceTurnGuardTest {
    @Test
    fun preservesUrduScriptDuringNormalization() {
        val normalized = VoiceTurnGuard.normalize("السلام علیکم، JARVIS!")
        assertTrue(normalized.contains("السلام"))
        assertTrue(normalized.contains("علیکم"))
        assertTrue(normalized.contains("jarvis"))
    }

    @Test
    fun recognizesUrduSpeakerEchoWhilePlaybackIsActive() {
        val guard = VoiceTurnGuard()
        assertTrue(
            guard.isLikelyAssistantEcho(
                transcript = "آپ کا کام مکمل ہو گیا ہے",
                assistantText = "آپ کا کام مکمل ہو گیا ہے، مزید کیا مدد چاہیے؟",
                playbackActive = true
            )
        )
    }

    @Test
    fun doesNotClassifySpeechAsEchoWhenPlaybackIsInactive() {
        val guard = VoiceTurnGuard()
        assertFalse(
            guard.isLikelyAssistantEcho(
                transcript = "Please open my scholarship list",
                assistantText = "Please open my scholarship list now",
                playbackActive = false
            )
        )
    }

    @Test
    fun rejectsMatchingWordsBelowTheOverlapThreshold() {
        val guard = VoiceTurnGuard()
        assertFalse(
            guard.isLikelyAssistantEcho(
                transcript = "please open camera",
                assistantText = "please check the weather forecast today",
                playbackActive = true
            )
        )
    }

    @Test
    fun suppressesOnlyImmediateDuplicateFinalResults() {
        val guard = VoiceTurnGuard()
        assertFalse(guard.isDuplicateUserTurn("Hello JARVIS", nowMs = 1_000))
        assertTrue(guard.isDuplicateUserTurn("hello, jarvis!", nowMs = 1_500))
        assertFalse(guard.isDuplicateUserTurn("hello jarvis", nowMs = 3_000))
    }

    @Test
    fun doesNotTreatDifferentUrduUtterancesAsDuplicates() {
        val guard = VoiceTurnGuard()
        assertFalse(guard.isDuplicateUserTurn("مجھے اسکالرشپ تلاش کرو", nowMs = 1_000))
        assertFalse(guard.isDuplicateUserTurn("مجھے نوکری تلاش کرو", nowMs = 1_100))
    }
}
