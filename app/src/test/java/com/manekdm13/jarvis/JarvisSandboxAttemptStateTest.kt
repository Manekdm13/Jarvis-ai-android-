package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSandboxAttemptStateTest {
    private fun readyAttempt(id: String = "attempt-1"): JarvisSandboxAttemptState =
        JarvisSandboxAttemptState.newAttempt(id)
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "approval-sha256", 100L, 10_000L))
            .reduce(JarvisSandboxAttemptState.Event.BeginStaging)
            .reduce(JarvisSandboxAttemptState.Event.StagingCompleted("workspace-sha256"))
            .reduce(JarvisSandboxAttemptState.Event.LaunchAccepted("sandbox-uid-42", "fence-1"))
            .reduce(JarvisSandboxAttemptState.Event.ExecutionStarted)

    @Test
    fun successRequiresSupervisorEvidenceRequiredChecksAndConfirmedTeardown() {
        val running = readyAttempt()
        val exited = running.reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            fencingToken = "fence-1",
            exitCode = 0,
            evidenceDigest = "receipt-sha256",
            requiredChecksPassed = true
        ))
        assertEquals(JarvisSandboxAttemptState.Phase.TERMINATING, exited.phase)
        assertNotEquals(JarvisSandboxAttemptState.Phase.SUCCEEDED, exited.phase)

        val completed = exited.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed)
        assertEquals(JarvisSandboxAttemptState.Phase.SUCCEEDED, completed.phase)
        assertEquals(running.revision + 2L, completed.revision)
    }

    @Test
    fun zeroExitWithoutRequiredChecksCannotBecomeSuccess() {
        val exited = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "receipt-sha256", requiredChecksPassed = false
        ))
        val completed = exited.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed)
        assertEquals(JarvisSandboxAttemptState.Phase.FAILED, completed.phase)
    }

    @Test
    fun nonZeroExitCannotBecomeSuccessEvenWhenChecksFlagIsTrue() {
        val exited = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 17, "receipt-sha256", requiredChecksPassed = true
        ))
        assertEquals(JarvisSandboxAttemptState.Phase.FAILED,
            exited.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed).phase)
    }

    @Test
    fun unconfirmedTeardownQuarantinesAttempt() {
        val exited = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "receipt-sha256", requiredChecksPassed = true
        ))
        val quarantined = exited.reduce(JarvisSandboxAttemptState.Event.TeardownFailed("process_tree_still_alive"))
        assertEquals(JarvisSandboxAttemptState.Phase.QUARANTINED, quarantined.phase)
    }

    @Test
    fun supervisorLossNeverAssumesWorkloadWasKilled() {
        val quarantined = readyAttempt().reduce(JarvisSandboxAttemptState.Event.SupervisorLost())
        assertEquals(JarvisSandboxAttemptState.Phase.QUARANTINED, quarantined.phase)
    }

    @Test
    fun runningCancellationWaitsForConfirmedTeardown() {
        val cancelling = readyAttempt().reduce(JarvisSandboxAttemptState.Event.CancelRequested("user_cancelled"))
        assertEquals(JarvisSandboxAttemptState.Phase.TERMINATING, cancelling.phase)
        assertEquals(JarvisSandboxAttemptState.Phase.CANCELLED,
            cancelling.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed).phase)
    }

    @Test
    fun cancellationBeforeLaunchDoesNotCreateAWorkload() {
        val authorized = JarvisSandboxAttemptState.newAttempt("attempt-prelaunch")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "approval", 1L, 2L))
        assertEquals(JarvisSandboxAttemptState.Phase.CANCELLED,
            authorized.reduce(JarvisSandboxAttemptState.Event.CancelRequested("user_cancelled")).phase)
    }

    @Test(expected = IllegalArgumentException::class)
    fun expiredApprovalIsRejected() {
        JarvisSandboxAttemptState.newAttempt("expired")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "approval", 100L, 100L))
    }

    @Test(expected = IllegalArgumentException::class)
    fun missingUserApprovalIsRejected() {
        JarvisSandboxAttemptState.newAttempt("unapproved")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(false, "approval", 1L, 2L))
    }

    @Test(expected = IllegalArgumentException::class)
    fun staleWorkerRevisionCannotOverwriteNewerState() {
        val state = readyAttempt()
        state.reduce(JarvisSandboxAttemptState.Event.ExecutionStarted, expectedRevision = state.revision - 1L)
    }

    @Test(expected = IllegalArgumentException::class)
    fun staleOrForeignProcessTokenCannotReportCompletion() {
        readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "old-worker-token", 0, "receipt", true
        ))
    }

    @Test(expected = IllegalArgumentException::class)
    fun executionCannotStartBeforeAuthorizationAndStaging() {
        JarvisSandboxAttemptState.newAttempt("not-ready")
            .reduce(JarvisSandboxAttemptState.Event.ExecutionStarted)
    }

    @Test
    fun eachAcceptedTransitionAdvancesRevisionExactlyOnce() {
        val initial = JarvisSandboxAttemptState.newAttempt("revision-test")
        val authorized = initial.reduce(JarvisSandboxAttemptState.Event.Authorize(true, "scope", 1L, 2L))
        val staged = authorized.reduce(JarvisSandboxAttemptState.Event.BeginStaging)
        assertEquals(1L, authorized.revision)
        assertEquals(2L, staged.revision)
        assertTrue(staged.revision > initial.revision)
    }

    @Test
    fun timeoutCannotBecomeSuccessEvenIfAnEarlierExitLookedSuccessful() {
        val exited = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "receipt-sha256", requiredChecksPassed = true
        ))
        val timedOut = exited.reduce(JarvisSandboxAttemptState.Event.TimedOut("teardown_deadline"))
        assertEquals(JarvisSandboxAttemptState.Phase.FAILED,
            timedOut.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed).phase)
    }

    @Test(expected = IllegalArgumentException::class)
    fun duplicateCompletionCallbackIsRejectedAfterFirstExit() {
        val exited = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "receipt-sha256", requiredChecksPassed = true
        ))
        exited.reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "duplicate-receipt", requiredChecksPassed = true
        ))
    }


    @Test(expected = IllegalArgumentException::class)
    fun negativeExecutionExitCodeIsRejected() {
        readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", -1, "receipt-sha256", requiredChecksPassed = false
        ))
    }

    @Test
    fun restoreRejectsLaunchedStateWithoutSandboxFence() {
        val running = readyAttempt()
        assertThrows(IllegalArgumentException::class.java) {
            JarvisSandboxAttemptState.restore(
                attemptId = running.attemptId,
                phase = JarvisSandboxAttemptState.Phase.RUNNING,
                revision = running.revision,
                approvalScopeDigest = running.approvalScopeDigest,
                stagedWorkspaceDigest = running.stagedWorkspaceDigest,
                sandboxId = running.sandboxId,
                fencingToken = null,
                candidateExitCode = null,
                candidateEvidenceDigest = null,
                requiredChecksPassed = false,
                terminationReason = null
            )
        }
    }

    @Test
    fun restoreRejectsQuarantineWithoutWorkspaceEvidenceAndReason() {
        val running = readyAttempt()
        assertThrows(IllegalArgumentException::class.java) {
            JarvisSandboxAttemptState.restore(
                attemptId = running.attemptId,
                phase = JarvisSandboxAttemptState.Phase.QUARANTINED,
                revision = running.revision,
                approvalScopeDigest = running.approvalScopeDigest,
                stagedWorkspaceDigest = null,
                sandboxId = running.sandboxId,
                fencingToken = running.fencingToken,
                candidateExitCode = null,
                candidateEvidenceDigest = null,
                requiredChecksPassed = false,
                terminationReason = null
            )
        }
    }

    @Test
    fun restoreAcceptsAConsistentSuccessfulSnapshot() {
        val success = readyAttempt().reduce(JarvisSandboxAttemptState.Event.ExecutionFinished(
            "fence-1", 0, "receipt-sha256", requiredChecksPassed = true
        )).reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed)
        val restored = JarvisSandboxAttemptState.restore(
            attemptId = success.attemptId,
            phase = success.phase,
            revision = success.revision,
            approvalScopeDigest = success.approvalScopeDigest,
            stagedWorkspaceDigest = success.stagedWorkspaceDigest,
            sandboxId = success.sandboxId,
            fencingToken = success.fencingToken,
            candidateExitCode = success.candidateExitCode,
            candidateEvidenceDigest = success.candidateEvidenceDigest,
            requiredChecksPassed = success.requiredChecksPassed,
            terminationReason = success.terminationReason
        )
        assertEquals(JarvisSandboxAttemptState.Phase.SUCCEEDED, restored.phase)
        assertEquals(success.revision, restored.revision)
    }

    @Test(expected = IllegalArgumentException::class)
    fun completionBeforeExecutionStartedIsRejected() {
        JarvisSandboxAttemptState.newAttempt("launch-not-started")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "scope", 1L, 9L))
            .reduce(JarvisSandboxAttemptState.Event.BeginStaging)
            .reduce(JarvisSandboxAttemptState.Event.StagingCompleted("workspace"))
            .reduce(JarvisSandboxAttemptState.Event.LaunchAccepted("sandbox", "fence"))
            .reduce(JarvisSandboxAttemptState.Event.ExecutionFinished("fence", 0, "receipt", true))
    }

}
