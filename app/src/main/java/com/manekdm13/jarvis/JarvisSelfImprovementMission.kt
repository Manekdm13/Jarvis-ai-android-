package com.manekdm13.jarvis

/**
 * A user-approved authorization envelope for JARVIS to improve its own product.
 *
 * The envelope deliberately authorizes internal engineering actions only. External
 * effects (publishing, messaging, spending, production deployment, data deletion,
 * permission changes) remain separately approved at execution time.
 */
data class JarvisSelfImprovementMission(
    val id: String,
    val goal: String,
    val approvedByUser: Boolean,
    val createdAtMillis: Long,
    val expiresAtMillis: Long,
    val maxChangedFiles: Int = DEFAULT_MAX_CHANGED_FILES,
    val maxBuildMinutes: Int = DEFAULT_MAX_BUILD_MINUTES,
    val maxNetworkMegabytes: Int = DEFAULT_MAX_NETWORK_MEGABYTES,
    val allowedDomains: Set<JarvisSelfImprovementDomain> = JarvisSelfImprovementDomain.entries.toSet(),
    val allowedPaths: Set<String> = DEFAULT_ALLOWED_PATHS,
    val executionState: JarvisSelfImprovementExecutionState =
        JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST
) {
    init {
        require(id.isNotBlank()) { "Mission ID cannot be blank." }
        require(goal.isNotBlank()) { "Self-improvement goal cannot be blank." }
        require(createdAtMillis >= 0L && expiresAtMillis > createdAtMillis) {
            "Mission expiry must be later than its creation time."
        }
        require(maxChangedFiles in 1..MAX_CHANGED_FILES_LIMIT)
        require(maxBuildMinutes in 1..MAX_BUILD_MINUTES_LIMIT)
        require(maxNetworkMegabytes in 1..MAX_NETWORK_MEGABYTES_LIMIT)
        require(allowedPaths.isNotEmpty() && allowedPaths.size <= 32 &&
            allowedPaths.all { path ->
                path.isNotBlank() && path.length <= 180 && !path.startsWith("/") &&
                    path.split("/").none { it.isBlank() || it == "." || it == ".." }
            }) { "Mission repository paths must be safe relative path prefixes." }
    }

    fun authorizationScope(): JarvisAgentMissionScope = JarvisAgentMissionScope(
        missionId = id,
        approved = approvedByUser,
        allowedToolIds = if (approvedByUser) setOf("self_improvement.*") else emptySet(),
        expiresAtMillis = expiresAtMillis
    )

    companion object {
        const val DEFAULT_MAX_CHANGED_FILES = 40
        const val DEFAULT_MAX_BUILD_MINUTES = 30
        const val DEFAULT_MAX_NETWORK_MEGABYTES = 512
        const val MAX_CHANGED_FILES_LIMIT = 500
        const val MAX_BUILD_MINUTES_LIMIT = 240
        const val MAX_NETWORK_MEGABYTES_LIMIT = 10_240
        val DEFAULT_ALLOWED_PATHS = setOf(
            "app/src/main",
            "app/src/test",
            "app/src/androidTest",
            "worker/src",
            "worker/test",
            "scripts",
            "tests",
            "docs"
        )
    }
}

/**
 * Runtime routing state is persisted with the approval envelope.
 * New missions wait for a separately qualified host; the legacy state exists
 * only so pre-gate missions can still receive an explicit Termux pause request.
 */
enum class JarvisSelfImprovementExecutionState {
    WAITING_FOR_DEDICATED_HOST,
    DEDICATED_HOST_QUALIFIED,
    LEGACY_TERMUX_DISPATCHED
}

enum class JarvisSelfImprovementDomain {
    INTELLIGENCE,
    RESEARCH,
    PRODUCTIVITY,
    BROWSER_TOOLS,
    FILES,
    ANDROID_ACTIONS,
    VOICE,
    MEMORY,
    SPECIALIST_SYSTEMS,
    OFFLINE_RUNTIME,
    ONLINE_RUNTIME,
    USER_INTERFACE,
    TASK_RECOVERY,
    SECURITY,
    BUILD_AND_TEST_TOOLING
}
