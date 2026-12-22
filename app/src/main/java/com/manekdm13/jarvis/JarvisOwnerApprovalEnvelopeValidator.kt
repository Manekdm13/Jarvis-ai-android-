package com.manekdm13.jarvis

import java.util.Locale

/**
 * Local pre-signing validation for the exact approval contract enforced again
 * by the dedicated host. This is defense in depth, not a replacement for the
 * host's pinned-key ECDSA verification or attempt-ledger checks.
 *
 * Plain Kotlin data keeps the policy independently unit-testable without
 * depending on Android's stubbed org.json implementation.
 */
internal object JarvisOwnerApprovalEnvelopeValidator {
    private const val MAX_SAFE_INTEGER = 9_007_199_254_740_991L
    private const val MAX_LIFETIME_MS = 10 * 60 * 1000L

    private val requiredFields = setOf(
        "schema_version", "owner_id", "mission_id", "attempt_id", "task_id",
        "workspace_digest", "fencing_token", "command_profile", "allowed_paths",
        "resource_limits", "network_policy", "issued_at_ms", "expires_at_ms",
        "signing_key_id"
    )

    private val profileChecks = mapOf(
        "python-tests" to "python_tests",
        "python-compile" to "python_compile",
        "worker-specialists" to "worker_specialist_tests"
    )

    private val resourceCaps = mapOf(
        "cpu_millis" to 16_000L,
        "memory_bytes" to 16L * 1024 * 1024 * 1024,
        "disk_bytes" to 10L * 1024 * 1024 * 1024,
        "pids" to 512L,
        "wall_clock_ms" to 60L * 60 * 1000,
        "output_bytes" to 64L * 1024 * 1024
    )

    private val forbiddenSegments = setOf(
        ".git", ".ssh", ".aws", ".azure", ".config", ".npm", ".cache", ".env",
        ".npmrc", ".pypirc", ".netrc", "secrets", "secret", "credentials", "credential"
    )
    private val forbiddenNames = setOf(
        ".env", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519",
        "authorized_keys", "google-services.json", "local.properties", "gradle.properties"
    )
    private val forbiddenSuffixes = listOf(
        ".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".mobileprovision"
    )

    fun validate(
        approval: Map<String, Any?>,
        expectedOwnerId: String,
        expectedSigningKeyId: String,
        nowMillis: Long = System.currentTimeMillis()
    ) {
        require(approval.keys == requiredFields) {
            "Approval has missing, unknown, or unsupported fields."
        }
        require(expectedOwnerId.isNotBlank() && expectedSigningKeyId.isNotBlank()) {
            "Pinned owner and signing-key identities are required."
        }
        require(safeInteger(approval["schema_version"]) == 1L &&
            approval["owner_id"] == expectedOwnerId &&
            approval["signing_key_id"] == expectedSigningKeyId) {
            "Approval schema, owner, or pinned signing-key identity is invalid."
        }

        require((approval["mission_id"] as? String)?.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")) == true &&
            (approval["task_id"] as? String)?.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")) == true &&
            (approval["attempt_id"] as? String)?.matches(Regex("[a-z0-9][a-z0-9-]{0,47}")) == true &&
            (approval["workspace_digest"] as? String)?.matches(Regex("[0-9a-f]{64}")) == true &&
            (approval["fencing_token"] as? String)?.matches(Regex("[0-9a-f]{64,128}")) == true &&
            approval["command_profile"] in profileChecks.keys &&
            approval["network_policy"] == "deny_all") {
            "Approval mission, task, attempt, workspace, fencing, profile, or network scope is invalid."
        }

        val issued = safeInteger(approval["issued_at_ms"])
        val expires = safeInteger(approval["expires_at_ms"])
        require(issued != null && expires != null &&
            issued >= 0L && expires > issued &&
            nowMillis >= issued && nowMillis < expires &&
            expires - issued <= MAX_LIFETIME_MS) {
            "Approval is expired, not yet valid, or exceeds the ten-minute lifetime cap."
        }

        val paths = approval["allowed_paths"] as? List<*>
            ?: throw IllegalArgumentException("Owner-approved paths must be an array.")
        require(paths.size in 1..64) { "Owner-approved path list must contain 1–64 entries." }
        val seen = mutableSetOf<String>()
        for (pathValue in paths) {
            val path = pathValue as? String
                ?: throw IllegalArgumentException("Owner-approved paths must contain strings only.")
            require(isSafePath(path)) {
                "Owner approval contains a protected, malformed, or unsafe path."
            }
            require(seen.add(path.lowercase(Locale.ROOT))) {
                "Owner approval contains duplicate or case-colliding paths."
            }
        }

        val limits = approval["resource_limits"] as? Map<*, *>
            ?: throw IllegalArgumentException("Owner approval resource limits must be an object.")
        val limitKeys = limits.keys.filterIsInstance<String>().toSet()
        require(limitKeys.size == limits.size && limitKeys == resourceCaps.keys) {
            "Owner approval must specify every exact resource limit."
        }
        for ((name, cap) in resourceCaps) {
            val value = safeInteger(limits[name])
            require(value != null && value in 1..cap) {
                "Owner approval resource limit is missing, unsafe, or above the host cap: $name."
            }
        }
    }

    private fun safeInteger(value: Any?): Long? {
        // The host verifier requires Python int, not float—even values such as
        // 1.0 are rejected. Accept only JSON integer representations here.
        val longValue = when (value) {
            is Byte -> value.toLong()
            is Short -> value.toLong()
            is Int -> value.toLong()
            is Long -> value
            else -> return null
        }
        if (kotlin.math.abs(longValue.toDouble()) > MAX_SAFE_INTEGER.toDouble()) return null
        return longValue
    }

    private fun isSafePath(path: String): Boolean {
        if (path.isBlank() || path.length > 180 ||
            path.startsWith("/") || path.startsWith("\\") ||
            path.contains("\\") || path.contains('\u0000') ||
            path.any { it.code < 0x20 } ||
            Regex("^[A-Za-z]:").containsMatchIn(path)) return false

        val parts = path.split("/")
        if (parts.any { it.isBlank() || it == "." || it == ".." }) return false
        val lowered = parts.map { it.lowercase(Locale.ROOT) }
        val name = lowered.last()
        if (lowered.any { it in forbiddenSegments } || name in forbiddenNames ||
            name.startsWith(".env.") || forbiddenSuffixes.any { name.endsWith(it) }) return false
        return true
    }
}
