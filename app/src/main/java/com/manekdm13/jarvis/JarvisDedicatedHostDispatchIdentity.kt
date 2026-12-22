package com.manekdm13.jarvis

import java.security.MessageDigest

/** Stable idempotency identity for one approved dedicated-host execution attempt. */
internal object JarvisDedicatedHostDispatchIdentity {
    fun dispatchId(hostId: String, missionId: String, attemptId: String): String {
        require(hostId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) { "Invalid dedicated host ID." }
        require(missionId.isNotBlank() && missionId.length <= 128) { "Invalid mission ID." }
        require(attemptId.matches(Regex("[a-z0-9][a-z0-9-]{0,47}"))) { "Invalid execution attempt ID." }
        return "host-" + sha256("$hostId:$missionId:$attemptId").take(48)
    }

    fun taskId(hostId: String, dispatchId: String): String {
        require(hostId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) { "Invalid dedicated host ID." }
        require(dispatchId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}"))) { "Invalid dispatch ID." }
        return "dispatch-" + sha256("$hostId:$dispatchId").take(40)
    }

    private fun sha256(value: String): String =
        MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
}
