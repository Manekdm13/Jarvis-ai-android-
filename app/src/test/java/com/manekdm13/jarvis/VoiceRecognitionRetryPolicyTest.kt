package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class VoiceRecognitionRetryPolicyTest {
    @Test
    fun backsOffExponentiallyAndCapsTheDelay() {
        val policy = VoiceRecognitionRetryPolicy(initialDelayMs = 500L, maxDelayMs = 4_000L)

        assertEquals(500L, policy.nextDelayMs())
        assertEquals(1_000L, policy.nextDelayMs())
        assertEquals(2_000L, policy.nextDelayMs())
        assertEquals(4_000L, policy.nextDelayMs())
        assertEquals(4_000L, policy.nextDelayMs())
    }

    @Test
    fun successfulRecognitionResetsTheRetrySequence() {
        val policy = VoiceRecognitionRetryPolicy(initialDelayMs = 300L, maxDelayMs = 2_400L)

        assertEquals(300L, policy.nextDelayMs())
        assertEquals(600L, policy.nextDelayMs())
        policy.reset()
        assertEquals(300L, policy.nextDelayMs())
    }

    @Test
    fun rejectsInvalidDelayBounds() {
        try {
            VoiceRecognitionRetryPolicy(initialDelayMs = 0L)
            throw AssertionError("Expected invalid initial delay to be rejected")
        } catch (_: IllegalArgumentException) {
            // Expected.
        }

        try {
            VoiceRecognitionRetryPolicy(initialDelayMs = 1_000L, maxDelayMs = 500L)
            throw AssertionError("Expected max delay below initial delay to be rejected")
        } catch (_: IllegalArgumentException) {
            // Expected.
        }
    }
}
