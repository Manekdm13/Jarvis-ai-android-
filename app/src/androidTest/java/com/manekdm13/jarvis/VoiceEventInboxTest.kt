package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import org.junit.Assert.assertNull
import org.junit.After
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

/** Exercises encrypted transcript persistence across fresh inbox instances. */
class VoiceEventInboxTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val preferencesName = "jarvis_voice_inbox_test_" + UUID.randomUUID()
    private val keyAlias = "jarvis_voice_inbox_test_" + UUID.randomUUID().toString().replace("-", "")

    private fun inbox() = VoiceEventInbox(context, preferencesName, keyAlias)

    @After
    fun cleanIsolatedInbox() {
        context.getSharedPreferences(preferencesName, 0).edit().clear().commit()
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
    }

    @Test
    fun transcriptSurvivesFreshInstanceUntilAcknowledged() {
        val inbox = inbox()
        val transcript = "durable voice inbox test ${System.currentTimeMillis()}"
        val queued = inbox.enqueueTranscript(transcript)
        assertNotNull("Transcript should be persisted", queued)
        val event = requireNotNull(queued)

        val recovered = inbox().pending().firstOrNull { it.id == event.id }
        assertNotNull("Fresh inbox instance must recover the pending transcript", recovered)
        assertEquals(transcript, recovered?.transcript)
        assertTrue("Acknowledgement should remove the delivered event", inbox().acknowledge(event.id))
        assertFalse("Acknowledged event must not be delivered again",
            inbox().pending().any { it.id == event.id })
    }

    @Test
    fun fullInboxCanBeDrainedAndAcceptsNewTranscriptsAfterReload() {
        val store = inbox()
        val events = (1..100).map { index ->
            requireNotNull(store.enqueueTranscript("capacity test transcript $index"))
        }
        assertNull("The bounded inbox must reject the 101st pending transcript",
            store.enqueueTranscript("overflow transcript"))
        assertNotNull(store.loadError)

        assertTrue("Acknowledgement must work after a capacity warning",
            store.acknowledge(events.first().id))
        assertNull("A successful reload should clear the transient full status", store.loadError)
        assertNotNull("A newly available slot should accept a transcript",
            store.enqueueTranscript("transcript after draining"))
    }

    @Test
    fun blankTranscriptIsNotQueued() {
        assertEquals(null, inbox().enqueueTranscript("   "))
    }
    @Test
    fun missingKeystoreKeyPreservesPendingTranscriptCiphertext() {
        val preferencesName = "jarvis_voice_inbox_test_" + UUID.randomUUID()
        val keyAlias = "jarvis_voice_inbox_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(preferencesName, 0)
        try {
            val inbox = VoiceEventInbox(context, preferencesName, keyAlias)
            assertNotNull(inbox.enqueueTranscript("private transcript that must survive key loss"))
            val originalCiphertext = preferences.getString("transcripts_ciphertext_v1", null)
            assertNotNull(originalCiphertext)

            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)

            val restored = VoiceEventInbox(context, preferencesName, keyAlias)
            assertThrows(IllegalStateException::class.java) { restored.pending() }
            assertNotNull(restored.loadError)
            assertEquals(originalCiphertext, preferences.getString("transcripts_ciphertext_v1", null))
            assertThrows(IllegalStateException::class.java) {
                restored.enqueueTranscript("replacement must not overwrite pending data")
            }
            assertEquals(originalCiphertext, preferences.getString("transcripts_ciphertext_v1", null))
            val reloadedKeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            assertFalse(reloadedKeyStore.containsAlias(keyAlias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
        }
    }

}
