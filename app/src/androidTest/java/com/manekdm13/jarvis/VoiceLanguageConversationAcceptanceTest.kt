package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Emulator acceptance coverage for per-turn Urdu/English reply selection and
 * durable transcript handoff. This deliberately does not pretend to validate
 * live ASR/TTS provider availability; that requires a physical-device check.
 */
@RunWith(AndroidJUnit4::class)
class VoiceLanguageConversationAcceptanceTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun romanUrduRequestThenEnglishFollowUpSwitchesReplyLanguagePerTurn() {
        val turns = listOf(
            "Jarvis mujhe kal ki scholarship deadlines check karke batao",
            "Now explain the application requirements in English"
        )

        val replyLanguages = turns.map { VoiceLanguagePolicy.replyLanguageTag(it) }

        assertEquals(
            listOf(VoiceLanguagePolicy.URDU_TAG, VoiceLanguagePolicy.ENGLISH_TAG),
            replyLanguages
        )
    }

    @Test
    fun urduScriptAndMixedUrduEnglishRemainUrduTurns() {
        val turns = listOf(
            "مجھے اسکالرشپ کی آخری تاریخ بتاؤ",
            "مجھے scholarship کی deadlines بتاؤ"
        )

        turns.forEach { transcript ->
            assertEquals(
                "Urdu script or mixed-language utterances must select Urdu replies",
                VoiceLanguagePolicy.URDU_TAG,
                VoiceLanguagePolicy.replyLanguageTag(transcript)
            )
        }
    }

    @Test
    fun multilingualTurnSequenceIsDurablyQueuedAndRecoveredInOrder() {
        val inbox = VoiceEventInbox(context)
        val marker = "voice-language-acceptance-" + java.lang.System.currentTimeMillis()
        val transcripts = listOf(
            "$marker mujhe scholarship ki deadline batao",
            "$marker Please explain the eligibility in English",
            "$marker مجھے جواب اردو میں دیں"
        )

        val queued = transcripts.map { transcript ->
            requireNotNull(inbox.enqueueTranscript(transcript)) {
                "Each recognized turn must be durably queued before delivery"
            }
        }

        val recoveredInbox = VoiceEventInbox(context)
        val recovered = queued.map { event ->
            requireNotNull(recoveredInbox.pending().firstOrNull { it.id == event.id }) {
                "A fresh inbox instance must recover every pending voice turn"
            }
        }

        assertEquals(transcripts, recovered.map { it.transcript })
        assertEquals(
            listOf(
                VoiceLanguagePolicy.URDU_TAG,
                VoiceLanguagePolicy.ENGLISH_TAG,
                VoiceLanguagePolicy.URDU_TAG
            ),
            recovered.map { VoiceLanguagePolicy.replyLanguageTag(it.transcript) }
        )

        recovered.forEach { event ->
            assertTrue("Delivered voice turn must be acknowledgeable", recoveredInbox.acknowledge(event.id))
        }
        val queuedIds = queued.map { it.id }.toSet()
        assertTrue(
            "Acknowledged test turns must not remain pending",
            VoiceEventInbox(context).pending().none { it.id in queuedIds }
        )
        assertNotNull("Instrumentation context must be available", context)
    }
}
