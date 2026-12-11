package com.manekdm13.jarvis

import java.util.Locale
import java.util.UUID

/**
 * Converts a direct voice/chat instruction into one broad, persisted self-improvement
 * mission. It intentionally recognizes imperative requests about JARVIS itself and
 * does not mistake questions about how the user can improve for authorization.
 */
internal object JarvisSelfImprovementCommand {
    private val directIntent = Regex(
        """^(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+)?(?:improve\s+yourself|upgrade\s+yourself|make\s+yourself\s+(?:better|more capable)|become\s+more capable|become\s+better(?:\s+and\s+better)+|(?:always|keep|continue)\s+(?:(?:be|on)\s+)?improv(?:e|ing)(?:\s+yourself)?|never\s+stop\s+improving(?:\s+yourself)?|keep\s+getting\s+better|improve\s+your\s+(?:own\s+)?(?:capabilities|intelligence|reasoning|tools|system)|find\s+your\s+weaknesses\s+and\s+fix\s+them|self[- ]improve)(?:\b|$)""",
        RegexOption.IGNORE_CASE
    )

    fun isDirectApproval(instruction: String): Boolean {
        val normalized = instruction.trim().lowercase(Locale.ROOT)
        return normalized in setOf("improve", "jarvis improve", "jarvis, improve") ||
            (normalized.length in 4..500 && directIntent.containsMatchIn(normalized))
    }

    fun createApprovedMission(
        instruction: String,
        nowMillis: Long = System.currentTimeMillis(),
        lifetimeMillis: Long = DEFAULT_MISSION_LIFETIME_MILLIS
    ): JarvisSelfImprovementMission {
        require(isDirectApproval(instruction)) { "A direct self-improvement instruction is required." }
        require(lifetimeMillis in 60_000L..MAX_MISSION_LIFETIME_MILLIS)
        return JarvisSelfImprovementMission(
            id = UUID.randomUUID().toString(),
            goal = instruction.trim(),
            approvedByUser = true,
            createdAtMillis = nowMillis,
            expiresAtMillis = nowMillis + lifetimeMillis,
            // A broad improvement instruction covers all internal JARVIS domains.
            // Consequential external actions remain outside this mission's authority.
            allowedDomains = JarvisSelfImprovementDomain.entries.toSet()
        )
    }

    const val DEFAULT_MISSION_LIFETIME_MILLIS = 24L * 60L * 60L * 1000L
    const val MAX_MISSION_LIFETIME_MILLIS = 7L * 24L * 60L * 60L * 1000L
}
