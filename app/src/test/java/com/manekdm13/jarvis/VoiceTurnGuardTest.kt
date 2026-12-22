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
    fun userCanInterruptPlaybackWithStopCommandInEnglishAndUrdu() {
        val guard = VoiceTurnGuard()
        assertTrue(guard.isLikelyUserBargeIn("stop", "I will now explain the result", true))
        assertTrue(guard.isLikelyUserBargeIn("بس", "میں آپ کو جواب دے رہا ہوں", true))
        assertFalse(guard.isLikelyUserBargeIn("stop", "I will now explain the result", false))
    }

    @Test
    fun shortStopWordsAreNotMistakenForAssistantEchoOrInterruptions() {
        val guard = VoiceTurnGuard()
        assertFalse(guard.isLikelyUserBargeIn("stop", "I said stop before continuing", true))
        assertFalse(guard.isLikelyUserBargeIn("بس", "بس ایک لمحہ، میں وضاحت کرتا ہوں", true))
        assertTrue(guard.isLikelyUserBargeIn("stop", "I will now explain the result", true))
    }

    @Test
    fun partialAssistantEchoDoesNotInterruptPlayback() {
        val guard = VoiceTurnGuard()
        assertFalse(guard.isLikelyUserBargeIn("I found three useful", "I found three useful opportunities for you", true))
        assertFalse(guard.isLikelyUserBargeIn("آپ کا کام مکمل", "آپ کا کام مکمل ہو گیا ہے", true))
    }

    @Test
    fun distinctUserSpeechCanInterruptLongAssistantResponse() {
        val guard = VoiceTurnGuard()
        assertTrue(guard.isLikelyUserBargeIn("please change the topic", "I found three useful opportunities for you", true))
    }

    @Test
    fun ignoresShortBackgroundSpeechButAllowsExplicitStopWords() {
        val guard = VoiceTurnGuard()
        assertFalse(guard.isLikelyUserBargeIn("hello", "I am explaining the result now", true))
        assertTrue(guard.isLikelyUserBargeIn("wait", "I am explaining the result now", true))
        assertTrue(guard.isLikelyUserBargeIn("نہیں", "میں جواب دے رہا ہوں", true))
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
