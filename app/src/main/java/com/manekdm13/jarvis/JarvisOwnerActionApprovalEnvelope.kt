package com.manekdm13.jarvis

import java.util.UUID

/** Exact Worker tool action approval envelope; intentionally separate from Firecracker mission approvals. */
internal object JarvisOwnerActionApprovalEnvelope {
    private const val LIFETIME_MS = 2 * 60 * 1000L
    private const val MAX_SAFE_INTEGER = 9_007_199_254_740_991L
    private const val MAX_INPUT_BYTES = 12_000

    fun create(
        ownerId: String,
        signingKeyId: String,
        deviceId: String,
        toolName: String,
        input: Map<String, Any?>,
        nowMillis: Long = System.currentTimeMillis(),
        approvalId: String = "owner-approval-" + UUID.randomUUID().toString()
    ): Map<String, Any?> {
        require(ownerId.matches(Regex("[A-Za-z0-9._:-]{3,96}"))) {
            "Owner approval owner ID is invalid."
        }
        require(signingKeyId.matches(Regex("[A-Za-z0-9._:-]{3,128}"))) {
            "Owner approval signing-key ID is invalid."
        }
        require(deviceId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) {
            "Owner approval paired device ID is invalid."
        }
        require(toolName.matches(Regex("[a-z][a-z0-9]*(?:\\.[a-z][a-z0-9]*){1,4}"))) {
            "Owner approval tool name is invalid."
        }
        require(approvalId.matches(Regex("[A-Za-z0-9._:-]{8,96}"))) {
            "Owner approval ID is invalid."
        }
        require(nowMillis in 0..(MAX_SAFE_INTEGER - LIFETIME_MS)) {
            "Owner approval issue time is outside the safe timestamp range."
        }

        val normalizedInput = JarvisOwnerApprovalCanonicalizer.toPlainValue(input) as? Map<*, *>
            ?: throw IllegalArgumentException("Owner approval input must be a JSON object.")
        val canonicalInput = JarvisOwnerApprovalCanonicalizer.canonical(normalizedInput)
        require(canonicalInput.toByteArray(Charsets.UTF_8).size <= MAX_INPUT_BYTES) {
            "Owner approval input exceeds the supported size limit."
        }

        val expiresAt = Math.addExact(nowMillis, LIFETIME_MS)
        return linkedMapOf(
            "schema_version" to 1L,
            "owner_id" to ownerId,
            "device_id" to deviceId,
            "signing_key_id" to signingKeyId,
            "approval_id" to approvalId,
            "tool_name" to toolName,
            "input" to normalizedInput,
            "issued_at_ms" to nowMillis,
            "expires_at_ms" to expiresAt
        )
    }
}
