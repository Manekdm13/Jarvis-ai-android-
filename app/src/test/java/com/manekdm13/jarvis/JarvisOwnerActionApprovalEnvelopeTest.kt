package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisOwnerActionApprovalEnvelopeTest {
    private val input = mapOf(
        "proposal" to "exact reviewed text",
        "price_minor" to 2500L,
        "attachments" to listOf("portfolio.pdf")
    )

    @Test
    fun createsVersionedApprovalBoundToExactToolInputAndTwoMinuteExpiry() {
        val envelope = JarvisOwnerActionApprovalEnvelope.create(
            ownerId = "jarvis-owner-primary",
            signingKeyId = "jarvis-owner-p256-test",
            deviceId = "android-ci-device",
            toolName = "marketplace.upwork.proposal.submit",
            input = input,
            nowMillis = 1_800_000_000_000L,
            approvalId = "owner-approval-test-123456"
        )
        assertEquals(1L, envelope["schema_version"])
        assertEquals("jarvis-owner-primary", envelope["owner_id"])
        assertEquals("android-ci-device", envelope["device_id"])
        assertEquals("jarvis-owner-p256-test", envelope["signing_key_id"])
        assertEquals("owner-approval-test-123456", envelope["approval_id"])
        assertEquals("marketplace.upwork.proposal.submit", envelope["tool_name"])
        assertEquals(input, envelope["input"])
        assertEquals(1_800_000_000_000L, envelope["issued_at_ms"])
        assertEquals(1_800_000_120_000L, envelope["expires_at_ms"])
        assertFalse(envelope.containsKey("signature"))
        assertEquals(
            """{"approval_id":"owner-approval-test-123456","device_id":"android-ci-device","expires_at_ms":1800000120000,"input":{"attachments":["portfolio.pdf"],"price_minor":2500,"proposal":"exact reviewed text"},"issued_at_ms":1800000000000,"owner_id":"jarvis-owner-primary","schema_version":1,"signing_key_id":"jarvis-owner-p256-test","tool_name":"marketplace.upwork.proposal.submit"}""",
            String(JarvisOwnerApprovalCanonicalizer.approvalBytes(envelope), Charsets.UTF_8)
        )
    }

    @Test
    fun rejectsInvalidToolNamesAndOwnerKeyIdentities() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create("owner", "key", "android-ci-device", "marketplace..submit", input, 1000L)
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create("", "key-123", "android-ci-device", "marketplace.submit", input, 1000L)
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create("owner-123", "", "android-ci-device", "marketplace.submit", input, 1000L)
        }
    }

    @Test
    fun rejectsInvalidPairedDeviceIdentity() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create(
                "owner-123", "key-123", "bad device id", "marketplace.submit", input, 1000L
            )
        }
    }

    @Test
    fun rejectsMalformedApprovalIdsAndTimestampOverflow() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create(
                "owner-123", "key-123", "android-ci-device", "marketplace.submit", input, 1000L, "bad id"
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create(
                "owner-123", "key-123", "android-ci-device", "marketplace.submit", input, Long.MAX_VALUE - 100
            )
        }
    }

    @Test
    fun rejectsUnsupportedInputValuesAndOversizedCanonicalInput() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create(
                "owner-123", "key-123", "android-ci-device", "marketplace.submit", mapOf("fraction" to 1.5), 1000L
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerActionApprovalEnvelope.create(
                "owner-123", "key-123", "android-ci-device", "marketplace.submit", mapOf("text" to "x".repeat(13_000)), 1000L
            )
        }
    }
}
