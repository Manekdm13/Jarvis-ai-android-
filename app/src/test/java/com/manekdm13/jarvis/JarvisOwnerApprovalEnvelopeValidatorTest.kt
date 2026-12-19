package com.manekdm13.jarvis

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerApprovalEnvelopeValidatorTest {
    private val ownerId = "jarvis-owner-primary"
    private val keyId = "jarvis-owner-p256-0123456789abcdef01234567"
    private val now = 1_800_000_000_000L

    private fun validApproval(): JSONObject = JSONObject()
        .put("schema_version", 1)
        .put("owner_id", ownerId)
        .put("mission_id", "mission-123")
        .put("attempt_id", "attempt-001")
        .put("task_id", "task-123")
        .put("workspace_digest", "a".repeat(64))
        .put("fencing_token", "b".repeat(64))
        .put("command_profile", "python-tests")
        .put("allowed_paths", JSONArray().put("scripts").put("tests"))
        .put("resource_limits", JSONObject()
            .put("cpu_millis", 2000)
            .put("memory_bytes", 1024L * 1024 * 1024)
            .put("disk_bytes", 1024L * 1024 * 1024)
            .put("pids", 64)
            .put("wall_clock_ms", 60_000)
            .put("output_bytes", 1_000_000))
        .put("network_policy", "deny_all")
        .put("issued_at_ms", now - 1_000)
        .put("expires_at_ms", now + 60_000)
        .put("signing_key_id", keyId)

    private fun validate(value: JSONObject) =
        JarvisOwnerApprovalEnvelopeValidator.validate(value, ownerId, keyId, now)

    @Test
    fun acceptsCompleteBoundedApproval() {
        validate(validApproval())
    }

    @Test
    fun rejectsStringSchemaVersionEvenWhenItLooksNumeric() {
        val value = validApproval().put("schema_version", "1")
        assertThrows(IllegalArgumentException::class.java) { validate(value) }
    }

    @Test
    fun rejectsUnsupportedProfileAndNetworkPolicy() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("command_profile", "arbitrary-shell"))
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("network_policy", "allow_internet"))
        }
    }

    @Test
    fun rejectsExpiredAndOverlongApprovals() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("expires_at_ms", now))
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("expires_at_ms", now + 10 * 60 * 1000L + 1))
        }
    }

    @Test
    fun rejectsProtectedAndCaseCollidingPaths() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("allowed_paths", JSONArray().put("scripts").put(".GIT/config")))
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("allowed_paths", JSONArray().put("scripts").put("Scripts")))
        }
    }

    @Test
    fun rejectsIncompleteOrExcessiveResourceLimits() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("resource_limits", JSONObject().put("cpu_millis", 1)))
        }
        assertThrows(IllegalArgumentException::class.java) {
            val limits = validApproval().getJSONObject("resource_limits")
            validate(validApproval().put("resource_limits", limits.put("memory_bytes", 17L * 1024 * 1024 * 1024)))
        }
    }

    @Test
    fun rejectsFractionalIntegralLookingAndUnsafeTimestamps() {
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("issued_at_ms", now - 0.5))
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("issued_at_ms", (now - 1_000).toDouble()))
        }
        assertThrows(IllegalArgumentException::class.java) {
            validate(validApproval().put("expires_at_ms", 9_007_199_254_740_992L))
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
}
