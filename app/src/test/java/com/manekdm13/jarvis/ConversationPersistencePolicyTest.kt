package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class ConversationPersistencePolicyTest {
    @Test
    fun transientNotificationTurnIsExcludedFromEveryLaterSnapshot() {
        val policy = ConversationPersistencePolicy()
        val notificationTurn = listOf(
            "YOU: read notifications",
            "JARVIS: A private message preview"
        )
        policy.markTransient(notificationTurn)

        assertEquals(emptyList<String>(), policy.persistable(notificationTurn))
        assertEquals(
            listOf("YOU: hello", "JARVIS: Hi."),
            policy.persistable(notificationTurn + listOf("YOU: hello", "JARVIS: Hi."))
        )
    }

    @Test
    fun transientTurnIsAlsoExcludedFromAiPromptHistory() {
        val policy = ConversationPersistencePolicy()
        val sensitiveDigest = "JARVIS: Bank notification preview"
        policy.markTransient(listOf(sensitiveDigest))

        val history = listOf(
            "YOU: read notifications",
            sensitiveDigest,
            "YOU: explain photosynthesis"
        )
        val promptHistory = policy.persistable(history).joinToString("\n")

        assertEquals("YOU: read notifications\nYOU: explain photosynthesis", promptHistory)
        org.junit.Assert.assertFalse(promptHistory.contains("Bank notification preview"))
    }

    @Test
    fun transientMarkerIsReleasedAfterItsLinesLeaveTheRollingTranscript() {
        val policy = ConversationPersistencePolicy()
        val line = "JARVIS: Private preview"
        policy.markTransient(listOf(line))

        assertEquals(emptyList<String>(), policy.persistable(listOf(line)))
        assertEquals(listOf("JARVIS: ordinary answer"), policy.persistable(listOf("JARVIS: ordinary answer")))
        // A later, independently created line with the same text is no longer linked
        // to the old transient turn once the original line has left the transcript.
        assertEquals(listOf(line), policy.persistable(listOf(line)))
    }
}
