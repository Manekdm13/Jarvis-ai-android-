package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceRecognitionRestartGateTest {
    @Test
    fun restartIsRejectedUntilSessionIsActive() {
        val gate = VoiceRecognitionRestartGate()
        assertFalse(gate.requestRestart())
        assertFalse(gate.consumeRestart())
    }

    @Test
    fun onlyOneDelayedRestartCanBeQueuedAtATime() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()

        assertTrue(gate.requestRestart())
        assertFalse(gate.requestRestart())
        assertTrue(gate.consumeRestart())
        assertFalse(gate.consumeRestart())
    }

    @Test
    fun audioFocusLossCanCancelPendingRestartAndScheduleAgainOnGain() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()

        assertTrue(gate.requestRestart())
        assertTrue(gate.cancelRestart())
        assertFalse(gate.consumeRestart())

        // Audio focus is granted again; a fresh restart must be accepted.
        assertTrue(gate.requestRestart())
        assertTrue(gate.consumeRestart())
        assertFalse(gate.consumeRestart())
    }

    @Test
    fun cancellingWithoutPendingRestartIsSafeAndIdempotent() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()

        assertFalse(gate.cancelRestart())
        assertFalse(gate.cancelRestart())
        assertTrue(gate.requestRestart())
    }

    @Test
    fun stoppingSessionInvalidatesPendingRestart() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()
        assertTrue(gate.requestRestart())

        gate.deactivate()

        assertFalse(gate.isActive)
        assertFalse(gate.consumeRestart())
        assertFalse(gate.requestRestart())
    }

    @Test
    fun aNewSessionCanScheduleAfterPreviousSessionStops() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()
        assertTrue(gate.requestRestart())
        gate.deactivate()
        gate.activate()

        assertTrue(gate.requestRestart())
        assertTrue(gate.consumeRestart())
    }
}
