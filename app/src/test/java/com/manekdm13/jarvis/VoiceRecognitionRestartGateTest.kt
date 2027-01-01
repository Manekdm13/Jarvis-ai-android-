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
    fun repeatedRecognitionFailuresUseBoundedExponentialBackoff() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()

        assertTrue(gate.nextRetryDelayMs() == 650L)
        assertTrue(gate.nextRetryDelayMs() == 1_300L)
        assertTrue(gate.nextRetryDelayMs() == 2_600L)
        assertTrue(gate.nextRetryDelayMs() == 5_200L)
        assertTrue(gate.nextRetryDelayMs() == 8_000L)
        assertTrue(gate.nextRetryDelayMs() == null)
    }

    @Test
    fun successfulSpeechResetsFailureBudget() {
        val gate = VoiceRecognitionRestartGate()
        gate.activate()
        repeat(4) { gate.nextRetryDelayMs() }
        gate.markHealthy()

        assertTrue(gate.nextRetryDelayMs() == 650L)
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
