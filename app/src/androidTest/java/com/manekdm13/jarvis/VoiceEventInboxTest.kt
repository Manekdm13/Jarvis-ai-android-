package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/** Exercises encrypted transcript persistence across fresh inbox instances. */
class VoiceEventInboxTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun transcriptSurvivesFreshInstanceUntilAcknowledged() {
        val inbox = VoiceEventInbox(context)
        val transcript = "durable voice inbox test ${System.currentTimeMillis()}"
        val queued = inbox.enqueueTranscript(transcript)
        assertNotNull("Transcript should be persisted", queued)
        val event = requireNotNull(queued)

        val recovered = VoiceEventInbox(context).pending().firstOrNull { it.id == event.id }
        assertNotNull("Fresh inbox instance must recover the pending transcript", recovered)
        assertEquals(transcript, recovered?.transcript)
        assertTrue("Acknowledgement should remove the delivered event", VoiceEventInbox(context).acknowledge(event.id))
        assertFalse("Acknowledged event must not be delivered again",
            VoiceEventInbox(context).pending().any { it.id == event.id })
    }

    @Test
    fun blankTranscriptIsNotQueued() {
        assertEquals(null, VoiceEventInbox(context).enqueueTranscript("   "))
    }
}
