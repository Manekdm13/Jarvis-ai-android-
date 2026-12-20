package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import java.io.ByteArrayInputStream

class AiGatewayClientResponseLimitTest {
    @Test
    fun readsResponseWithinConfiguredByteLimit() {
        val body = """{"ok":true,"tool":"marketplace.peopleperhour.proposals.submit"}"""
        assertEquals(
            body,
            readBoundedGatewayResponse(ByteArrayInputStream(body.toByteArray(Charsets.UTF_8)), 256)
        )
    }

    @Test
    fun rejectsResponseThatExceedsConfiguredByteLimit() {
        val body = "x".repeat(65)
        assertThrows(IllegalStateException::class.java) {
            readBoundedGatewayResponse(ByteArrayInputStream(body.toByteArray(Charsets.UTF_8)), 64)
        }
    }

    @Test
    fun rejectsMalformedUtf8ResponseInsteadOfReplacingBytes() {
        val malformed = byteArrayOf(0xC3.toByte(), 0x28)
        assertThrows(IllegalStateException::class.java) {
            readBoundedGatewayResponse(ByteArrayInputStream(malformed), 64)
        }
    }

    @Test
    fun acceptsEmptyResponseStream() {
        assertEquals("", readBoundedGatewayResponse(null, 64))
    }
}
