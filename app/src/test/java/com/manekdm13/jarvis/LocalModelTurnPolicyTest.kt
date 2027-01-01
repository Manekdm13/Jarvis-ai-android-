package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test

class LocalModelTurnPolicyTest {
    @Test
    fun acceptsNormalStopReason() {
        LocalModelTurnPolicy.requireComplete("stop")
    }

    @Test
    fun acceptsFutureNonTruncationReasons() {
        LocalModelTurnPolicy.requireComplete("future_reason")
    }

    @Test
    fun rejectsMissingEndOfTurnMarker() {
        val error = assertThrows(IllegalStateException::class.java) {
            LocalModelTurnPolicy.requireComplete(null)
        }
        assertEquals(
            "LiteRT-LM ended the stream without a verifiable end-of-turn marker. JARVIS discarded the incomplete response.",
            error.message
        )
    }

    @Test
    fun rejectsContextWindowExhaustion() {
        val error = assertThrows(IllegalStateException::class.java) {
            LocalModelTurnPolicy.requireComplete("max_tokens")
        }
        assertEquals(
            "The local model exhausted its context window and returned an incomplete answer. Please shorten the request and try again.",
            error.message
        )
    }
}
