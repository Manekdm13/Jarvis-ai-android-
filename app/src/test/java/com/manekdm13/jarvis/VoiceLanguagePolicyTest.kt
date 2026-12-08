package com.manekdm13.jarvis

import java.util.Locale
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceLanguagePolicyTest {
    @Test
    fun selectsUrduAsInitialRecognitionLocaleWhenDeviceIsUrdu() {
        assertEquals(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.initialRecognitionTag(Locale.forLanguageTag("ur-PK")))
    }

    @Test
    fun usesEnglishFallbackForOtherDeviceLocales() {
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.initialRecognitionTag(Locale.US))
    }

    @Test
    fun recognizesUrduScriptEvenWhenMixedWithEnglish() {
        val transcript = "مجھے scholarship کی deadlines بتاؤ"
        assertTrue(VoiceLanguagePolicy.containsUrduScript(transcript))
        assertEquals(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.replyLanguageTag(transcript))
    }

    @Test
    fun recognizesCommonRomanUrduPhrasesMixedWithEnglish() {
        assertEquals(
            VoiceLanguagePolicy.URDU_TAG,
            VoiceLanguagePolicy.replyLanguageTag("Jarvis mujhe kal scholarship deadlines check karke batao")
        )
        assertEquals(
            VoiceLanguagePolicy.URDU_TAG,
            VoiceLanguagePolicy.replyLanguageTag("Please mera report check karo")
        )
    }

    @Test
    fun keepsEnglishForEnglishOnlyTurns() {
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.replyLanguageTag("Check my scholarship deadlines"))
    }

    @Test
    fun doesNotMisclassifyOneAmbiguousRomanUrduTokenAsUrdu() {
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.replyLanguageTag("I will check kal"))
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.replyLanguageTag("The status hai ready"))
    }

    @Test
    fun normalizesUrduFallbackAndDefaultsUnknownFallbackToEnglish() {
        assertEquals(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.normalizeLanguageTag("ur"))
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.normalizeLanguageTag("fr-FR"))
        assertFalse(VoiceLanguagePolicy.containsUrduScript("This is English"))
    }

    @Test
    fun followsLanguageChangesOnEveryTurnWithoutPersistingPreviousTurn() {
        assertEquals(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.replyLanguageTag("mujhe madad chahiye"))
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.replyLanguageTag("Please check the report"))
        assertEquals(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.replyLanguageTag("مجھے جواب دیں"))
    }

    @Test
    fun doesNotTreatCommonEnglishWordsAsRomanUrdu() {
        assertEquals(VoiceLanguagePolicy.ENGLISH_TAG, VoiceLanguagePolicy.replyLanguageTag("Please check my scholarship deadline"))
    }

    @Test
    fun honorsExplicitFallbackForTranscriptsWithoutUrduSignals() {
        assertEquals(
            VoiceLanguagePolicy.URDU_TAG,
            VoiceLanguagePolicy.replyLanguageTag("Check the report", fallbackTag = "ur-PK")
        )
    }
}
