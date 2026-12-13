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

    /** Returns a user-named improvement target without confusing user tasks with JARVIS tasks. */
    fun targetTopic(instruction: String): String? {
        val normalized = instruction.trim()
        if (normalized.length !in 8..500) return null
        val match = Regex(
            """^(?:(?:hey\s+)?jarvis[,:]?\s+)?(?:please\s+)?(?:improve|upgrade|strengthen|optimize)\s+(?:on\s+)?(?:your\s+)?(.+)$""",
            RegexOption.IGNORE_CASE
        ).matchEntire(normalized) ?: return null
        val topic = match.groupValues[1].trim().trimEnd('.', '!', '?')
        if (topic.isBlank() || topic.matches(Regex("""(?:yourself|own (?:system|capabilities|intelligence|reasoning)|system|capabilities|intelligence|reasoning)(?:\b.*)?""", RegexOption.IGNORE_CASE))) return null
        if (topic.matches(Regex("""(?:my|me|our|the user's)\b.*""", RegexOption.IGNORE_CASE))) return null
        return topic.takeIf { it.length in 2..180 }
    }

    fun isDirectApproval(instruction: String): Boolean {
        val normalized = instruction.trim().lowercase(Locale.ROOT)
        return normalized in setOf("improve", "jarvis improve", "jarvis, improve") ||
            (normalized.length in 4..500 && directIntent.containsMatchIn(normalized)) ||
            targetTopic(instruction) != null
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
            goal = targetTopic(instruction)?.let { "Improve this JARVIS capability immediately: $it" }
                ?: "Find and implement the highest-impact evidence-backed improvement across JARVIS intelligence, autonomous execution, evaluation, recovery, and tool integration.",
            approvedByUser = true,
            createdAtMillis = nowMillis,
            expiresAtMillis = nowMillis + lifetimeMillis,
            // A broad improvement instruction covers all internal JARVIS domains.
            // Consequential external actions remain outside this mission's authority.
            allowedDomains = JarvisSelfImprovementDomain.entries.toSet()
        )
    }

    /**
     * Converts a user goal with verified Worker capability gaps into an internal
     * engineering mission. This authorizes repository work only; external actions
     * remain separately permissioned and are never dispatched by this factory.
     */
    fun createCapabilityAcquisitionMission(
        userGoal: String,
        nowMillis: Long = System.currentTimeMillis(),
        lifetimeMillis: Long = DEFAULT_MISSION_LIFETIME_MILLIS
    ): JarvisSelfImprovementMission {
        val normalizedGoal = userGoal.trim()
        require(normalizedGoal.length in 3..500) { "A bounded user goal is required for capability acquisition." }
        require(lifetimeMillis in 60_000L..MAX_MISSION_LIFETIME_MILLIS)
        return JarvisSelfImprovementMission(
            id = UUID.randomUUID().toString(),
            goal = "Acquire and verify the missing JARVIS capabilities needed to support this user goal: " +
                normalizedGoal + ". Implement internal integrations only; do not perform external actions.",
            approvedByUser = true,
            createdAtMillis = nowMillis,
            expiresAtMillis = nowMillis + lifetimeMillis,
            allowedDomains = JarvisSelfImprovementDomain.entries.toSet()
        )
    }

    const val DEFAULT_MISSION_LIFETIME_MILLIS = 24L * 60L * 60L * 1000L
    const val MAX_MISSION_LIFETIME_MILLIS = 7L * 24L * 60L * 60L * 1000L
}
