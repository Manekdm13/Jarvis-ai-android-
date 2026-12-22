package com.manekdm13.jarvis

import java.util.Locale

/**
 * Mirrors only a successfully created canonical income-improvement mission into
 * Android's encrypted ledger. The mirror always remains behind the host-qualification
 * gate; a Worker success response cannot assert that a host is qualified.
 *
 * Input is a plain Kotlin JSON tree so all validation can run in ordinary JVM tests.
 */
internal object JarvisIncomeImprovementMissionMirror {
    private const val TOOL_NAME = "income.operator.improvement.create"
    private const val PROVIDER = "jarvis-canonical-mission"

    private fun stringMap(value: Any?, field: String): Map<String, Any?> {
        val source = value as? Map<*, *>
            ?: throw IllegalArgumentException("$field must be a JSON object.")
        require(source.keys.all { it is String }) { "$field contains a non-string key." }
        return source.entries.associate { (key, item) -> (key as String) to item }
    }

    private fun exactLong(value: Any?): Long? {
        val number = value as? Number ?: return null
        val double = number.toDouble()
        if (!double.isFinite() || double < 0.0 || double % 1.0 != 0.0 ||
            double >= 9_007_199_254_740_992.0
        ) return null
        return number.toLong()
    }

    private fun exactInt(value: Any?): Int? {
        val number = exactLong(value) ?: return null
        return number.takeIf { it <= Int.MAX_VALUE.toLong() }?.toInt()
    }

    fun fromOwnerActionResponse(response: Map<String, Any?>): JarvisSelfImprovementMission? {
        if (response["tool"] != TOOL_NAME) return null
        require(response["ok"] == true) {
            "The Worker did not confirm the owner-approved income mission."
        }
        val result = stringMap(response["result"], "tool result")
        require(result["ok"] == true) {
            (result["error"] as? String).orEmpty().ifBlank {
                "The canonical mission was not created."
            }
        }
        val data = stringMap(result["data"], "canonical mission result")
        require(data["provider"] == PROVIDER &&
            data["status"] == "created" &&
            data["missionState"] == "created" &&
            data["externalActionPerformed"] == false &&
            data["executionEnabled"] == false &&
            data["marketplaceActionsEnabled"] == false
        ) {
            "The Worker did not confirm an execution-disabled canonical income mission."
        }

        val missionId = data["missionId"] as? String ?: ""
        require(missionId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,99}")) &&
            data["workflowId"] == missionId
        ) {
            "The canonical mission or Workflow identity is invalid."
        }
        val contractSha256 = data["contractSha256"] as? String ?: ""
        require(contractSha256.matches(Regex("[a-f0-9]{64}"))) {
            "The canonical mission contract digest is invalid."
        }
        val objective = data["objective"] as? String ?: ""
        require(objective.length in 100..4_000) {
            "The canonical mission objective is missing, too short, or oversized."
        }
        val createdAtMillis = exactLong(data["createdAtMillis"])
            ?: throw IllegalArgumentException("The canonical mission creation timestamp is invalid.")
        val expiresAtMillis = exactLong(data["expiresAtMillis"])
            ?: throw IllegalArgumentException("The canonical mission expiry timestamp is invalid.")
        require(expiresAtMillis ==
            createdAtMillis + JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS
        ) {
            "The canonical mission lifetime is not the exact seven-day contract."
        }

        val allowedPathsRaw = data["allowedPaths"] as? List<*>
            ?: throw IllegalArgumentException("The canonical mission allowed-path scope is missing.")
        require(allowedPathsRaw.size in 1..32) {
            "The canonical mission allowed-path scope is invalid."
        }
        require(allowedPathsRaw == listOf("worker/src", "worker/test", "scripts", "tests", "docs")) {
            "The canonical mission allowed-path scope differs from the approved fixed contract."
        }
        val forbiddenSegments = setOf(
            ".git", ".ssh", ".aws", ".azure", ".config", ".npm", ".cache", ".env",
            ".npmrc", ".pypirc", ".netrc", "secrets", "secret", "credentials", "credential",
        )
        val forbiddenNames = setOf(
            ".env", ".env.local", ".npmrc", ".pypirc", ".netrc", "id_rsa", "id_ed25519",
            "authorized_keys", "google-services.json", "local.properties", "gradle.properties",
            "credentials.json", "service-account.json", "serviceaccount.json",
            "secrets.json", "token.json", "oauth.json",
        )
        val protectedSuffixes = listOf(".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".mobileprovision")
        val allowedPaths = allowedPathsRaw.map { item ->
            val path = item as? String
                ?: throw IllegalArgumentException("The canonical mission path must be a string.")
            val parts = path.split("/")
            val loweredParts = parts.map { it.lowercase(Locale.ROOT) }
            val fileName = loweredParts.lastOrNull().orEmpty()
            require(path.isNotBlank() && path.length <= 180 &&
                !path.startsWith("/") && !path.contains('\\') && path.none { it.code == 0 } &&
                !path.matches(Regex("^[A-Za-z]:.*")) &&
                path.none { it.code < 32 || it.code == 127 } &&
                parts.none { it.isBlank() || it == "." || it == ".." } &&
                loweredParts.none { it in forbiddenSegments } &&
                fileName !in forbiddenNames &&
                !fileName.startsWith(".env.") && !fileName.startsWith("firebase-adminsdk-") &&
                protectedSuffixes.none { fileName.endsWith(it) }
            ) { "The canonical mission contains an unsafe or protected repository path." }
            path
        }.toSet()
        val caseFoldedPaths = allowedPaths.map { it.lowercase(Locale.ROOT) }.toSet()
        require(allowedPaths.size == allowedPathsRaw.size && caseFoldedPaths.size == allowedPathsRaw.size) {
            "The canonical mission contains duplicate or case-colliding allowed paths."
        }

        val limits = stringMap(data["resourceLimits"], "resource limits")
        require(limits.keys == setOf(
            "max_attempts", "max_wall_seconds", "max_parallel_tasks", "max_output_bytes"
        )) { "The canonical mission resource limits have missing or unknown fields." }
        val wallSeconds = exactInt(limits["max_wall_seconds"])
            ?: throw IllegalArgumentException("The canonical mission wall-time budget is invalid.")
        val maxAttempts = exactInt(limits["max_attempts"])
        val maxParallel = exactInt(limits["max_parallel_tasks"])
        val maxOutputBytes = exactInt(limits["max_output_bytes"])
        require(wallSeconds == 1_800 &&
            maxAttempts == 2 &&
            maxParallel == 1 &&
            maxOutputBytes == 1_000_000
        ) { "The canonical mission resource limits differ from the approved fixed contract." }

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
