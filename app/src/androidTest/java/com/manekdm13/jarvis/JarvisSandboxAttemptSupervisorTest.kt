package com.manekdm13.jarvis

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisSandboxAttemptSupervisorTest {
    private lateinit var context: Context
    private lateinit var supervisor: JarvisSandboxAttemptSupervisor
    private lateinit var missionStore: JarvisSelfImprovementMissionStore
    private lateinit var mission: JarvisSelfImprovementMission
    private var nowMillis = 500L

    @Before
    fun setUp() {
        context = InstrumentationRegistry.getInstrumentation().targetContext
        context.deleteSharedPreferences("jarvis_sandbox_attempt_ledger")
        context.deleteSharedPreferences("jarvis_self_improvement_missions")
        context.deleteSharedPreferences("jarvis_self_improvement_clock")
        supervisor = JarvisSandboxAttemptSupervisor(context) { nowMillis }
        missionStore = JarvisSelfImprovementMissionStore(context)
        mission = JarvisSelfImprovementMission(
            id = "sandbox-mission-1",
            goal = "Safely improve Developer Studio",
            approvedByUser = true,
            createdAtMillis = 100L,
            expiresAtMillis = 10_000L
        )
        missionStore.save(mission)
    }

    @Test
    fun onlyPersistedApprovedMissionCanAuthorizeAttempt() {
        val attempt = supervisor.create("supervised-1")
        val authorized = supervisor.authorize("supervised-1", mission)
        assertEquals(JarvisSandboxAttemptState.Phase.CREATED, attempt.phase)
        assertEquals(JarvisSandboxAttemptState.Phase.AUTHORIZED, authorized.phase)
        assertEquals(1L, authorized.revision)
        assertTrue(!authorized.approvalScopeDigest.isNullOrBlank())
    }

    @Test
    fun unpersistedMissionCannotAuthorizeAttempt() {
        val other = mission.copy(id = "not-persisted")
        supervisor.create("supervised-2")
        assertThrows(IllegalArgumentException::class.java) {
            supervisor.authorize("supervised-2", other)
        }
        assertEquals(JarvisSandboxAttemptState.Phase.CREATED, supervisor.load("supervised-2")?.phase)
    }

    @Test
    fun futureDatedMissionCannotBeAuthorizedEvenWhenPersisted() {
        val futureMission = mission.copy(createdAtMillis = nowMillis + 1L)
        missionStore.save(futureMission)
        supervisor.create("supervised-future")
        assertThrows(IllegalArgumentException::class.java) {
            supervisor.authorize("supervised-future", futureMission)
        }
        assertEquals(JarvisSandboxAttemptState.Phase.CREATED,
            supervisor.load("supervised-future")?.phase)
    }

    @Test
    fun expiredMissionCannotAdvanceAnAlreadyAuthorizedAttempt() {
        supervisor.create("supervised-expired")
        supervisor.authorize("supervised-expired", mission)
        nowMillis = mission.expiresAtMillis
        assertThrows(IllegalArgumentException::class.java) {
            supervisor.advance(
                "supervised-expired", mission, 1L,
                JarvisSandboxAttemptState.Event.BeginStaging
            )
        }
        assertEquals(JarvisSandboxAttemptState.Phase.AUTHORIZED,
            supervisor.load("supervised-expired")?.phase)
    }

    @Test
    fun backwardClockAdjustmentCannotExtendApprovalAfterAppRestart() {
        supervisor.create("supervised-clock-rollback")
        supervisor.authorize("supervised-clock-rollback", mission)
        nowMillis = 700L
        val restartedSupervisor = JarvisSandboxAttemptSupervisor(context) { nowMillis }
        val staged = restartedSupervisor.advance(
            "supervised-clock-rollback", mission, 1L,
            JarvisSandboxAttemptState.Event.BeginStaging
        )
        assertEquals(JarvisSandboxAttemptState.Phase.STAGING, staged.phase)
        nowMillis = 600L
        val afterRollback = JarvisSandboxAttemptSupervisor(context) { nowMillis }
        assertThrows(IllegalArgumentException::class.java) {
            afterRollback.advance(
                "supervised-clock-rollback", mission, 2L,
                JarvisSandboxAttemptState.Event.StagingCompleted("workspace-after-clock-rollback")
            )
        }
        assertEquals(JarvisSandboxAttemptState.Phase.STAGING,
            afterRollback.load("supervised-clock-rollback")?.phase)
    }

    @Test
    fun missionRevocationBlocksForwardProgress() {
        supervisor.create("supervised-3")
        supervisor.authorize("supervised-3", mission)
        assertTrue(missionStore.revoke(mission.id))
        assertThrows(IllegalArgumentException::class.java) {
            supervisor.advance(
                "supervised-3", mission, 1L,
                JarvisSandboxAttemptState.Event.BeginStaging
            )
        }
        assertEquals(JarvisSandboxAttemptState.Phase.AUTHORIZED, supervisor.load("supervised-3")?.phase)
    }

    @Test
    fun staleRevisionCannotAdvanceDurableAttempt() {
        supervisor.create("supervised-4")
        supervisor.authorize("supervised-4", mission)
        val staged = supervisor.advance(
            "supervised-4", mission, 1L,
            JarvisSandboxAttemptState.Event.BeginStaging
        )
        assertEquals(2L, staged.revision)
        assertThrows(IllegalArgumentException::class.java) {
            supervisor.advance(
                "supervised-4", mission, 1L,
                JarvisSandboxAttemptState.Event.StagingCompleted("workspace-digest")
            )
        }
        assertEquals(JarvisSandboxAttemptState.Phase.STAGING, supervisor.load("supervised-4")?.phase)
    }

    @Test
    fun recreatedSupervisorRestoresEncryptedAttemptAndContinuesWithPersistedApproval() {
        supervisor.create("supervised-restart")
        val authorized = supervisor.authorize("supervised-restart", mission)
        val restartedSupervisor = JarvisSandboxAttemptSupervisor(context) { nowMillis }

        val restored = restartedSupervisor.load("supervised-restart")
        assertEquals(JarvisSandboxAttemptState.Phase.AUTHORIZED, restored?.phase)
        assertEquals(authorized.revision, restored?.revision)

        val staged = restartedSupervisor.advance(
            "supervised-restart", mission, requireNotNull(restored).revision,
            JarvisSandboxAttemptState.Event.BeginStaging
        )
        assertEquals(JarvisSandboxAttemptState.Phase.STAGING, staged.phase)
        assertEquals(authorized.revision + 1L, staged.revision)
    }

    @Test
    fun launchCancellationRequiresConfirmedTeardown() {
        supervisor.create("supervised-5")
        var state = supervisor.authorize("supervised-5", mission)
        state = supervisor.advance("supervised-5", mission, state.revision,
            JarvisSandboxAttemptState.Event.BeginStaging)
        state = supervisor.advance("supervised-5", mission, state.revision,
            JarvisSandboxAttemptState.Event.StagingCompleted("workspace-digest"))
        state = supervisor.advance("supervised-5", mission, state.revision,
            JarvisSandboxAttemptState.Event.LaunchAccepted("sandbox-id", "fence"))
        assertEquals(JarvisSandboxAttemptState.Phase.LAUNCHING, state.phase)

        state = supervisor.cancel("supervised-5", state.revision, "user_cancelled")
        assertEquals(JarvisSandboxAttemptState.Phase.TERMINATING, state.phase)
        state = supervisor.confirmTeardown("supervised-5", state.revision)
        assertEquals(JarvisSandboxAttemptState.Phase.CANCELLED, state.phase)
    }
}
