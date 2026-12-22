package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisIncomeImprovementMissionMirrorTest {
    private val now = 1_800_000_000_000L

    private fun response(
        tool: String = "income.operator.improvement.create",
        provider: String = "jarvis-canonical-mission",
        overrides: Map<String, Any?> = emptyMap(),
    ): Map<String, Any?> {
        val data = mutableMapOf<String, Any?>(
            "provider" to provider,
            "status" to "created",
            "missionId" to "income-0123456789abcdef0123456789abcdef",
            "objective" to "Improve the missing Google Sheets delivery capability.",
            "createdAtMillis" to now,
            "expiresAtMillis" to now + JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS,
            "allowedPaths" to listOf("worker/src", "worker/test", "scripts", "tests", "docs"),
            "resourceLimits" to mapOf(
                "max_attempts" to 2,
                "max_wall_seconds" to 1800,
                "max_parallel_tasks" to 1,
                "max_output_bytes" to 1_000_000,
            ),
            "externalActionPerformed" to false,
            "executionEnabled" to false,
            "marketplaceActionsEnabled" to false,
        )
        data.putAll(overrides)
        return mapOf(
            "ok" to true,
            "tool" to tool,
            "result" to mapOf("ok" to true, "data" to data),
        )
    }

    @Test
    fun mirrorsOnlyConfirmedCanonicalMissionAndKeepsItWaitingForQualifiedHost() {
        val mission = requireNotNull(JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(response()))

        assertEquals("income-0123456789abcdef0123456789abcdef", mission.id)
        assertEquals("Improve the missing Google Sheets delivery capability.", mission.goal)
        assertTrue(mission.approvedByUser)
        assertEquals(now, mission.createdAtMillis)
        assertEquals(now + JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS, mission.expiresAtMillis)
        assertEquals(
            JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
            mission.executionState,
        )
        assertEquals(setOf("worker/src", "worker/test", "scripts", "tests", "docs"), mission.allowedPaths)
        assertFalse(mission.executionState == JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED)
    }

    @Test
    fun ignoresResponsesForOtherTools() {
        assertNull(JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(response(tool = "math.calculate")))
    }

    @Test
    fun rejectsUnconfirmedProviderOrExecutionEnabledResult() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(response(provider = "other-provider"))
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                response(overrides = mapOf("executionEnabled" to true))
            )
        }
    }

    @Test
    fun rejectsUnsafePathsAndInvalidResourceBudgets() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                response(overrides = mapOf("allowedPaths" to listOf("worker/src", "../secrets")))
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                response(overrides = mapOf(
                    "resourceLimits" to mapOf(
                        "max_attempts" to 2,
                        "max_wall_seconds" to 999_999,
                        "max_parallel_tasks" to 1,
                        "max_output_bytes" to 1_000_000,
                    )
                ))
            )
        }
    }


    @Test
    fun rejectsWindowsCaseCollidingAndCredentialBearingPathsAndNonExactBudgets() {
        val unsafePaths = listOf(
            "C:/private",
            "worker\\\\src",
            "worker/src/credentials.json",
            "worker/src/service-account.json",
            "worker/src/firebase-adminsdk-prod.json",
            "worker/src/gradle.properties",
            "worker/src/signing.mobileprovision",
            "worker/" + 1.toChar() + "hidden.py",
            listOf("worker/src", "WORKER/SRC").joinToString("|"),
        )
        for (path in unsafePaths) {
            val paths = if (path.contains("|")) path.split("|") else listOf(path)
            assertThrows(IllegalArgumentException::class.java) {
                JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                    response(overrides = mapOf("allowedPaths" to paths))
                )
            }
        }
        val extraBudget = mapOf(
            "max_attempts" to 2,
            "max_wall_seconds" to 1800,
            "max_parallel_tasks" to 1,
            "max_output_bytes" to 1_000_000,
            "unexpected" to 1,
        )
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                response(overrides = mapOf("resourceLimits" to extraBudget))
            )
        }
    }

    @Test
    fun rejectsFailedOrMalformedOwnerActionResponse() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                mapOf("ok" to false, "tool" to "income.operator.improvement.create")
            )
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(
                mapOf(
                    "ok" to true,
                    "tool" to "income.operator.improvement.create",
                    "result" to mapOf("ok" to false, "error" to "approval rejected"),
                )
            )
        }
    }
}
