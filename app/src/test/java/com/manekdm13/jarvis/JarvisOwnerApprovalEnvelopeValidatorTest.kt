package com.manekdm13.jarvis

import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerApprovalEnvelopeValidatorTest {
    private val ownerId = "jarvis-owner-primary"
    private val keyId = "jarvis-owner-p256-0123456789abcdef01234567"
    private val now = 1_800_000_000_000L

    private fun validApproval(): MutableMap<String, Any?> = mutableMapOf(
        "schema_version" to 1,
        "owner_id" to ownerId,
        "mission_id" to "mission-123",
        "attempt_id" to "attempt-001",
        "task_id" to "task-123",
        "workspace_digest" to "a".repeat(64),
        "fencing_token" to "b".repeat(64),
        "command_profile" to "python-tests",
        "allowed_paths" to listOf("scripts", "tests"),
        "resource_limits" to mutableMapOf<String, Any?>(
            "cpu_millis" to 2000,
            "memory_bytes" to 1024L * 1024 * 1024,
            "disk_bytes" to 1024L * 1024 * 1024,
            "pids" to 64,
            "wall_clock_ms" to 60_000,
            "output_bytes" to 1_000_000
        ),
        "network_policy" to "deny_all",
        "issued_at_ms" to now - 1_000,
        "expires_at_ms" to now + 60_000,
        "signing_key_id" to keyId
    )

    private fun validate(value: Map<String, Any?>) =
        JarvisOwnerApprovalEnvelopeValidator.validate(value, ownerId, keyId, now)

    @Test
    fun acceptsCompleteBoundedApproval() {
        validate(validApproval())
    }

    @Test
    fun rejectsStringSchemaVersionEvenWhenItLooksNumeric() {
        val value = validApproval().apply { put("schema_version", "1") }
        assertThrows(IllegalArgumentException::class.java) { validate(value) }
    }

    @Test
    fun rejectsUnsupportedProfileAndNetworkPolicy() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("command_profile", "arbitrary-shell") })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("network_policy", "allow_internet") })
        }
    }

    @Test
    fun rejectsExpiredAndOverlongApprovals() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("expires_at_ms", now) })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("expires_at_ms", now + 10 * 60 * 1000L + 1) })
        }
    }

    @Test
    fun rejectsProtectedAndCaseCollidingPaths() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("allowed_paths", listOf("scripts", ".GIT/config")) })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("allowed_paths", listOf("scripts", "Scripts")) })
        }
    }

    @Test
    fun rejectsIncompleteOrExcessiveResourceLimits() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("resource_limits", mapOf("cpu_millis" to 1)) })
        }
        assertThrows(IllegalArgumentException::class.java) {
            val limits = validApproval()["resource_limits"] as MutableMap<String, Any?>
            limits["memory_bytes"] = 17L * 1024 * 1024 * 1024
            validate(validApproval().apply { put("resource_limits", limits) })
        }
    }

    @Test
    fun rejectsFractionalIntegralLookingAndUnsafeTimestamps() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("issued_at_ms", now - 0.5) })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("issued_at_ms", (now - 1_000).toDouble()) })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("expires_at_ms", 9_007_199_254_740_992L) })
        }
    }

    @Test
    fun rejectsDifferentPinnedOwnerOrKey() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalEnvelopeValidator.validate(validApproval(), "other-owner", keyId, now)
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalEnvelopeValidator.validate(validApproval(), ownerId, "other-key", now)
        }
    }

    @Test
    fun rejectsMalformedFieldsAndNonStringPathEntries() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("extra", "unknown") })
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().apply { put("allowed_paths", listOf("scripts", 7)) })
        }
    }
}
