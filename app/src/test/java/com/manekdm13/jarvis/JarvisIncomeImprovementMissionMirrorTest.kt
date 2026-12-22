package com.manekdm13.jarvis

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisIncomeImprovementMissionMirrorTest {
    private val now = 1_800_000_000_000L

    private fun response(
        tool: String = "income.operator.improvement.create",
        provider: String = "jarvis-canonical-mission",
    ): JSONObject {
        val data = JSONObject()
            .put("provider", provider)
            .put("status", "created")
            .put("missionId", "income-0123456789abcdef0123456789abcdef")
            .put("objective", "Improve the missing Google Sheets delivery capability.")
            .put("createdAtMillis", now)
            .put("expiresAtMillis", now + JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS)
            .put("allowedPaths", JSONArray(listOf("worker/src", "worker/test", "scripts", "tests", "docs")))
            .put("resourceLimits", JSONObject()
                .put("max_attempts", 2)
                .put("max_wall_seconds", 1800)
                .put("max_parallel_tasks", 1)
                .put("max_output_bytes", 1_000_000))
            .put("externalActionPerformed", false)
            .put("executionEnabled", false)
            .put("marketplaceActionsEnabled", false)
        val toolResult = JSONObject().put("ok", true).put("data", data)
        return JSONObject()
            .put("ok", true)
            .put("tool", tool)
            .put("result", toolResult)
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
            val bad = response()
            bad.getJSONObject("result").getJSONObject("data").put("executionEnabled", true)
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(bad)
        }
    }

    @Test
    fun rejectsUnsafePathsAndInvalidResourceBudgets() {
        assertThrows(IllegalArgumentException::class.java) {
            val bad = response()
            bad.getJSONObject("result").getJSONObject("data")
                .put("allowedPaths", JSONArray(listOf("worker/src", "../secrets")))
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(bad)
        }
        assertThrows(IllegalArgumentException::class.java) {
            val bad = response()
            bad.getJSONObject("result").getJSONObject("data")
                .getJSONObject("resourceLimits").put("max_wall_seconds", 999_999)
            JarvisIncomeImprovementMissionMirror.fromOwnerActionResponse(bad)
        }
    }
}
