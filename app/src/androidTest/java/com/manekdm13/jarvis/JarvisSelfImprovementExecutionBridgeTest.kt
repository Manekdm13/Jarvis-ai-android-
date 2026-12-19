package com.manekdm13.jarvis

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementExecutionBridgeTest {
    private val context: Context = ApplicationProvider.getApplicationContext()

    @After
    fun clearLedgers() {
        context.getSharedPreferences("jarvis_self_improvement_missions", Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.getSharedPreferences("jarvis_self_improvement_history", Context.MODE_PRIVATE)
            .edit().clear().commit()
    }

    private class TestMissionRepository(
        initial: List<JarvisSelfImprovementMission>
    ) : JarvisSelfImprovementMissionAuthorizationRepository {
        private val persisted = initial.toMutableList()

        override fun findDedicatedHostQualifiedMissions(
            nowMillis: Long
        ): List<JarvisSelfImprovementMission> = persisted.filter {
            it.approvedByUser &&
                it.expiresAtMillis > nowMillis &&
                it.executionState == JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
        }

        fun revoke(missionId: String): Boolean {
            val index = persisted.indexOfFirst { it.id == missionId }
            if (index < 0) return false
            persisted[index] = persisted[index].copy(approvedByUser = false)
            return true
        }
    }

    private fun approvedMissions(): TestMissionRepository =
        TestMissionRepository(listOf(mission()))

    private fun mission() = JarvisSelfImprovementMission(
        id = "bridge-mission",
        goal = "Improve repository quality",
        approvedByUser = true,
        createdAtMillis = 1L,
        expiresAtMillis = 100_000L,
        maxChangedFiles = 5,
        executionState = JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
    )

    private fun finding() = JarvisImprovementFinding(
        id = "finding-1",
        title = "Missing repository execution bridge",
        domain = JarvisSelfImprovementDomain.BUILD_AND_TEST_TOOLING,
        evidence = "Repository inspection found no execution adapter.",
        severity = JarvisImprovementSeverity.HIGH,
        expectedImpact = 5,
        estimatedEffort = 3,
        regressionRisk = 2
    )

    private fun steps() = listOf(
        JarvisImprovementStep("implement", "Implement the bridge", setOf("unit", "build", "regression"))
    )

    private val noExternalApprovals = JarvisActionApprovalLedger { _, _, _, _ -> false }

    @Test(expected = IllegalStateException::class)
    fun waitingMissionCannotInspectOrModifyRepositoryBeforeDedicatedHostQualification() {
        val waiting = mission().copy(
            executionState = JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST
        )
        val store = JarvisSelfImprovementMissionStore(context).also { it.save(waiting) }
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                error("Inspection must not start before the host is independently qualified.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = error("Implementation must not start before host qualification.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = error("Validation must not start before host qualification.")
        }
        JarvisSelfImprovementExecutionBridge(
            store, JarvisSelfImprovementCoordinator(context)
        ).execute(waiting, "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L)
    }

    @Test
    fun executesInspectionImplementationAndValidationBeforeReviewReady() {
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                JarvisRepositoryInspection("abc123", listOf(finding()), "Read repository state.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = JarvisImprovementStepExecution(
                changedFiles = 1,
                passedChecks = step.requiredChecks,
                evidence = "Applied isolated patch and completed declared checks."
            )

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = JarvisImprovementValidation(10.0, 12.0, true, "Build and regression suite passed.")
        }

        val bridge = JarvisSelfImprovementExecutionBridge(
            approvedMissions(),
            JarvisSelfImprovementCoordinator(context)
        )
        val result = bridge.execute(
            mission(), "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L
        )

        assertEquals(JarvisImprovementState.READY_FOR_REVIEW, result.run.state)
        assertEquals("abc123", result.repositoryRevision)
        assertEquals(1, result.changedFiles)
        assertEquals(1, result.iterationsUsed)
        assertTrue(result.evidence.size >= 3)
    }

    @Test
    fun failedValidationTriggersRepairIterationAndCanRecover() {
        var validations = 0
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                JarvisRepositoryInspection("def456", listOf(finding()), "Inspected clean base revision.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = JarvisImprovementStepExecution(
                changedFiles = 1,
                passedChecks = step.requiredChecks,
                evidence = "Repair iteration ${iteration + 1} passed local checks."
            )

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ): JarvisImprovementValidation {
                validations++
                return if (validations == 1) {
                    JarvisImprovementValidation(10.0, 8.0, false, "First regression run failed.")
                } else {
                    JarvisImprovementValidation(10.0, 11.0, true, "Repair validation passed.")
                }
            }
        }

        val bridge = JarvisSelfImprovementExecutionBridge(
            approvedMissions(),
            JarvisSelfImprovementCoordinator(context)
        )
        val result = bridge.execute(
            mission(), "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L
        )

        assertEquals(JarvisImprovementState.READY_FOR_REVIEW, result.run.state)
        assertEquals(2, result.iterationsUsed)
        assertEquals(2, validations)
        assertEquals(2, result.changedFiles)
        assertEquals(1, result.run.iteration)
    }

    @Test
    fun exhaustedRepairBudgetBlocksInsteadOfClaimingSuccess() {
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                JarvisRepositoryInspection("ghi789", listOf(finding()), "Inspected repository.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = JarvisImprovementStepExecution(0, step.requiredChecks, "Required checks passed.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = JarvisImprovementValidation(10.0, 9.0, false, "Regression remains.")
        }

        val bridge = JarvisSelfImprovementExecutionBridge(
            approvedMissions(),
            JarvisSelfImprovementCoordinator(context)
        )
        val result = bridge.execute(
            mission(), "finding-1", steps(), workspace, noExternalApprovals,
            nowMillis = 10L, maxIterations = 1
        )

        assertEquals(JarvisImprovementState.BLOCKED, result.run.state)
        assertEquals(1, result.iterationsUsed)
    }

    @Test(expected = IllegalStateException::class)
    fun findingMustComeFromTheInspectedRepositorySnapshot() {
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                JarvisRepositoryInspection("jkl012", emptyList(), "No findings discovered.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = error("Implementation must not run without inspected evidence.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = error("Validation must not run without an implementation.")
        }

        JarvisSelfImprovementExecutionBridge(
            approvedMissions(),
            JarvisSelfImprovementCoordinator(context)
        ).execute(mission(), "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L)
    }
    @Test(expected = IllegalStateException::class)
    fun callerSuppliedApprovalCannotCreateAnAuthorizationGrant() {
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                error("Repository inspection must not run without persisted approval.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = error("Implementation must not run without persisted approval.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = error("Validation must not run without persisted approval.")
        }

        JarvisSelfImprovementExecutionBridge(
            JarvisSelfImprovementMissionStore(context),
            JarvisSelfImprovementCoordinator(context)
        ).execute(mission(), "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L)
    }

    @Test(expected = IllegalArgumentException::class)
    fun changedMissionEnvelopeCannotReuseAnExistingApproval() {
        val store = approvedMissions()
        val altered = mission().copy(goal = "Different goal")
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                error("Repository inspection must not run for a changed mission envelope.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ) = error("Implementation must not run for a changed mission envelope.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ) = error("Validation must not run for a changed mission envelope.")
        }

        JarvisSelfImprovementExecutionBridge(
            store, JarvisSelfImprovementCoordinator(context)
        ).execute(altered, "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L)
    }

    @Test(expected = IllegalStateException::class)
    fun missionRevocationDuringInspectionStopsBeforeAnyRepositoryMutation() {
        val store = approvedMissions()
        var implementationCalls = 0
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission): JarvisRepositoryInspection {
                assertTrue("The approved mission should be durably revoked.", store.revoke(mission.id))
                return JarvisRepositoryInspection(
                    "revoked123", listOf(finding()), "Mission was revoked during inspection."
                )
            }

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ): JarvisImprovementStepExecution {
                implementationCalls++
                error("Implementation must not run after mission revocation.")
            }

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ): JarvisImprovementValidation =
                error("Validation must not run after mission revocation.")
        }

        JarvisSelfImprovementExecutionBridge(
            store, JarvisSelfImprovementCoordinator(context)
        ).execute(
            mission(), "finding-1", steps(), workspace, noExternalApprovals, nowMillis = 10L
        )
    }

    @Test(expected = IllegalStateException::class)
    fun missionExpiryDuringInspectionStopsBeforeAnyRepositoryMutation() {
        var clockReads = 0
        val workspace = object : JarvisSelfImprovementWorkspace {
            override fun inspect(mission: JarvisSelfImprovementMission) =
                JarvisRepositoryInspection("expiry123", listOf(finding()), "Inspected before expiry.")

            override fun implementStep(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                step: JarvisImprovementStep,
                baseRevision: String,
                iteration: Int
            ): JarvisImprovementStepExecution =
                error("Implementation must not run after the mission expires.")

            override fun validate(
                mission: JarvisSelfImprovementMission,
                finding: JarvisImprovementFinding,
                baseRevision: String,
                iteration: Int
            ): JarvisImprovementValidation =
                error("Validation must not run after the mission expires.")
        }
        JarvisSelfImprovementExecutionBridge(
            approvedMissions(), JarvisSelfImprovementCoordinator(context)
        ).execute(
            mission(), "finding-1", steps(), workspace, noExternalApprovals,
            timeProvider = {
                clockReads++
                if (clockReads <= 4) 10L else 100_000L
            }
        )
    }

}
