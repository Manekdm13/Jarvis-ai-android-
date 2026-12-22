package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementMissionTest {
    @Test
    fun approvedMissionAuthorizesBroadInternalEngineeringNamespace() {
        val mission = JarvisSelfImprovementMission(
            id = "mission-1",
            goal = "Improve JARVIS across the whole product",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L
        )
        val scope = mission.authorizationScope()
        assertTrue(scope.approved)
        assertEquals(setOf("self_improvement.*"), scope.allowedToolIds)
        assertEquals(JarvisSelfImprovementDomain.entries.toSet(), mission.allowedDomains)
    }

    @Test
    fun unapprovedMissionCannotGrantAnyToolScope() {
        val mission = JarvisSelfImprovementMission(
            id = "mission-2",
            goal = "Improve JARVIS",
            approvedByUser = false,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L
        )
        assertFalse(mission.authorizationScope().approved)
        assertTrue(mission.authorizationScope().allowedToolIds.isEmpty())
    }

    @Test
    fun localMissionPersistenceAllowsWaitingButNotSelfAssertedHostQualification() {
        val waiting = JarvisSelfImprovementMission(
            id = "mission-waiting",
            goal = "Wait for independently qualified host",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L
        )
        JarvisSelfImprovementMissionPersistencePolicy.requireLocalSaveAllowed(waiting)

        val qualified = waiting.copy(
            executionState = JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
        )
        try {
            JarvisSelfImprovementMissionPersistencePolicy.requireLocalSaveAllowed(qualified)
            throw AssertionError("Local persistence must not self-assert dedicated-host qualification.")
        } catch (expected: IllegalArgumentException) {
            assertTrue(expected.message.orEmpty().contains("verified host attestation"))
        }
    }

    @Test
    fun missionBudgetsAreBoundedAndValidated() {
        val mission = JarvisSelfImprovementMission(
            id = "mission-3",
            goal = "Improve voice and task recovery",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L,
            maxChangedFiles = 75,
            maxBuildMinutes = 60,
            maxNetworkMegabytes = 1024,
            allowedDomains = setOf(JarvisSelfImprovementDomain.VOICE, JarvisSelfImprovementDomain.TASK_RECOVERY)
        )
        assertEquals(75, mission.maxChangedFiles)
        assertEquals(60, mission.maxBuildMinutes)
        assertEquals(1024, mission.maxNetworkMegabytes)
        assertEquals(2, mission.allowedDomains.size)
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsUnboundedFileChangeBudget() {
        JarvisSelfImprovementMission(
            id = "mission-4",
            goal = "Unlimited changes",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L,
            maxChangedFiles = 501
        )
    }

    @Test
    fun missionCarriesBoundedRepositoryPathAllowlist() {
        val mission = JarvisSelfImprovementMission(
            id = "mission-paths",
            goal = "Improve repository safely",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L
        )
        assertEquals(JarvisSelfImprovementMission.DEFAULT_ALLOWED_PATHS, mission.allowedPaths)
        assertTrue(mission.allowedPaths.contains("app/src/main"))
        assertFalse(mission.allowedPaths.any { it.startsWith("/") || ".." in it })
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsRepositoryPathTraversalInMissionScope() {
        JarvisSelfImprovementMission(
            id = "mission-paths-invalid",
            goal = "Do not escape repository",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L,
            allowedPaths = setOf("app/src/main", "../secrets")
        )
    }

    @Test(expected = IllegalArgumentException::class)
    fun rejectsInvalidMissionLifetime() {
        JarvisSelfImprovementMission(
            id = "mission-5",
            goal = "Invalid expiry",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 100L
        )
    }
}
