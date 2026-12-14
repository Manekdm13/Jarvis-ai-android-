package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class JarvisSandboxAttemptTerminalStateTest {
    private fun successfulAttempt(): JarvisSandboxAttemptState =
        JarvisSandboxAttemptState.newAttempt("terminal-success")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "scope", 1L, 9L))
            .reduce(JarvisSandboxAttemptState.Event.BeginStaging)
            .reduce(JarvisSandboxAttemptState.Event.StagingCompleted("workspace"))
            .reduce(JarvisSandboxAttemptState.Event.LaunchAccepted("sandbox", "fence"))
            .reduce(JarvisSandboxAttemptState.Event.ExecutionStarted)
            .reduce(JarvisSandboxAttemptState.Event.ExecutionFinished("fence", 0, "receipt", true))
            .reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed)

    @Test(expected = IllegalArgumentException::class)
    fun successfulAttemptCannotBeReopenedOrCancelled() {
        successfulAttempt().reduce(JarvisSandboxAttemptState.Event.CancelRequested("late_cancel"))
    }

    @Test(expected = IllegalArgumentException::class)
    fun quarantinedAttemptCannotBeDeclaredTerminatedWithoutSupervisorEvidence() {
        val running = JarvisSandboxAttemptState.newAttempt("terminal-quarantine")
            .reduce(JarvisSandboxAttemptState.Event.Authorize(true, "scope", 1L, 9L))
            .reduce(JarvisSandboxAttemptState.Event.BeginStaging)
            .reduce(JarvisSandboxAttemptState.Event.StagingCompleted("workspace"))
            .reduce(JarvisSandboxAttemptState.Event.LaunchAccepted("sandbox", "fence"))
        val quarantined = running.reduce(JarvisSandboxAttemptState.Event.SupervisorLost())
        quarantined.reduce(JarvisSandboxAttemptState.Event.TeardownConfirmed)
    }

    @Test
    fun reducerIsImmutableAndDoesNotMutatePreviouslyObservedState() {
        val initial = JarvisSandboxAttemptState.newAttempt("immutable")
        val authorized = initial.reduce(JarvisSandboxAttemptState.Event.Authorize(true, "scope", 1L, 9L))
        assertEquals(JarvisSandboxAttemptState.Phase.CREATED, initial.phase)
        assertEquals(0L, initial.revision)
        assertEquals(JarvisSandboxAttemptState.Phase.AUTHORIZED, authorized.phase)
        assertEquals(1L, authorized.revision)
    }
}
