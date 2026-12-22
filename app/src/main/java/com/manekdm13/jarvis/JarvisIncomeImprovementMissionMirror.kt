package com.manekdm13.jarvis

import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * Mirrors only a successfully created canonical income-improvement mission into
 * Android's encrypted ledger. The mirror always remains behind the host-qualification
 * gate; a Worker success response cannot assert that a host is qualified.
 */
internal object JarvisIncomeImprovementMissionMirror {
    private const val TOOL_NAME = "income.operator.improvement.create"
    private const val PROVIDER = "jarvis-canonical-mission"

    fun fromOwnerActionResponse(response: JSONObject): JarvisSelfImprovementMission? {
        if (response.optString("tool") != TOOL_NAME) return null
        require(response.optBoolean("ok", false)) {
            "The Worker did not confirm the owner-approved income mission."
        }
        val result = requireNotNull(response.optJSONObject("result")) {
            "The owner-action response has no tool result."
        }
        require(result.optBoolean("ok", false)) {
            result.optString("error").ifBlank { "The canonical mission was not created." }
        }
        val data = requireNotNull(result.optJSONObject("data")) {
            "The canonical mission result is missing."
        }
        require(data.optString("provider") == PROVIDER &&
            data.optString("status") == "created" &&
            data.optBoolean("externalActionPerformed", true) == false &&
            data.optBoolean("executionEnabled", true) == false &&
            data.optBoolean("marketplaceActionsEnabled", true) == false
        ) {
            "The Worker did not confirm an execution-disabled canonical income mission."
        }

        val missionId = data.optString("missionId")
        require(missionId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,99}"))) {
            "The canonical mission ID is invalid."
        }
        val objective = data.optString("objective")
        require(objective.isNotBlank() && objective.length <= 4_000) {
            "The canonical mission objective is missing or oversized."
        }
        val createdAtMillis = data.optLong("createdAtMillis", -1L)
        val expiresAtMillis = data.optLong("expiresAtMillis", -1L)
        require(createdAtMillis >= 0L &&
            expiresAtMillis > createdAtMillis &&
            expiresAtMillis - createdAtMillis <= JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS
        ) {
            "The canonical mission lifetime is invalid."
        }

        val pathsJson = requireNotNull(data.optJSONArray("allowedPaths")) {
            "The canonical mission allowed-path scope is missing."
        }
        require(pathsJson.length() in 1..32) { "The canonical mission allowed-path scope is invalid." }
        val allowedPaths = (0 until pathsJson.length()).map { index ->
            val value = pathsJson.optString(index)
            require(value.isNotBlank() && value.length <= 180 &&
                !value.startsWith("/") &&
                value.split("/").none { it.isBlank() || it == "." || it == ".." }
            ) { "The canonical mission contains an unsafe repository path." }
            value
        }.toSet()
        require(allowedPaths.size == pathsJson.length) {
            "The canonical mission contains duplicate allowed paths."
        }

        val limits = requireNotNull(data.optJSONObject("resourceLimits")) {
            "The canonical mission resource limits are missing."
        }
        val wallSeconds = limits.optInt("max_wall_seconds", -1)
        require(wallSeconds in 1..3_600) { "The canonical mission wall-time budget is invalid." }
        require(limits.optInt("max_attempts", -1) in 1..5 &&
            limits.optInt("max_parallel_tasks", -1) in 1..4 &&
            limits.optInt("max_output_bytes", -1) in 1_024..20_000_000
        ) { "The canonical mission resource limits are invalid." }

        return JarvisSelfImprovementMission(
            id = missionId,
            goal = objective,
            approvedByUser = true,
            createdAtMillis = createdAtMillis,
            expiresAtMillis = expiresAtMillis,
            maxChangedFiles = JarvisSelfImprovementMission.DEFAULT_MAX_CHANGED_FILES,
            maxBuildMinutes = ((wallSeconds + 59) / 60).coerceIn(1, 60),
            maxNetworkMegabytes = JarvisSelfImprovementMission.DEFAULT_MAX_NETWORK_MEGABYTES,
            allowedDomains = JarvisSelfImprovementDomain.entries.toSet(),
            allowedPaths = allowedPaths,
            executionState = JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
        )
    }
}
