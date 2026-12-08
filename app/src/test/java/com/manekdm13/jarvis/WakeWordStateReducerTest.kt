package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Test

class WakeWordStateReducerTest {
    @Test
    fun listeningRequiresPermissionAndExplicitConsent() {
        val noPermission = WakeWordStateReducer.reduce(
            WakeWordState(), WakeWordEvent.EnableRequested(false, true)
        )
        assertEquals(WakeWordMode.ERROR, noPermission.mode)
        assertFalse(noPermission.microphonePermissionGranted)

        val noConsent = WakeWordStateReducer.reduce(
            WakeWordState(), WakeWordEvent.EnableRequested(true, false)
        )
        assertEquals(WakeWordMode.ERROR, noConsent.mode)
        assertEquals("Wake-word mode requires explicit consent.", noConsent.error)
    }

    @Test
    fun wakeConversationReturnsToLocalWakeListeningAfterReply() {
        var state = WakeWordStateReducer.reduce(
            WakeWordState(), WakeWordEvent.EnableRequested(true, true)
        )
        assertEquals(WakeWordMode.READY, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.ForegroundServiceStarted)
        assertEquals(WakeWordMode.LISTENING_FOR_WAKE, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.WakePhraseDetected)
        assertEquals(WakeWordMode.CAPTURING_COMMAND, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.CommandCaptured)
        assertEquals(WakeWordMode.PROCESSING, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.ReplyStarted)
        assertEquals(WakeWordMode.SPEAKING, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.ReplyFinished)
        assertEquals(WakeWordMode.LISTENING_FOR_WAKE, state.mode)
    }

    @Test
    fun wakePhraseDuringAssistantSpeechInterruptsAndCapturesNextCommand() {
        val speaking = WakeWordState(
            mode = WakeWordMode.SPEAKING,
            microphonePermissionGranted = true,
            consentGranted = true
        )
        val interrupted = WakeWordStateReducer.reduce(
            speaking, WakeWordEvent.WakePhraseDetected
        )
        assertEquals(WakeWordMode.CAPTURING_COMMAND, interrupted.mode)
    }

    @Test
    fun detectorEventsCannotSkipForegroundServiceStartup() {
        val ready = WakeWordStateReducer.reduce(
            WakeWordState(), WakeWordEvent.EnableRequested(true, true)
        )
        val ignoredWake = WakeWordStateReducer.reduce(ready, WakeWordEvent.WakePhraseDetected)
        assertEquals(WakeWordMode.READY, ignoredWake.mode)
    }

    @Test
    fun pauseResumeAndStopAreSafe() {
        var state = WakeWordStateReducer.reduce(
            WakeWordState(), WakeWordEvent.EnableRequested(true, true)
        )
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.ForegroundServiceStarted)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.PauseRequested)
        assertEquals(WakeWordMode.PAUSED, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.ResumeRequested)
        assertEquals(WakeWordMode.READY, state.mode)
        state = WakeWordStateReducer.reduce(state, WakeWordEvent.StopRequested)
        assertEquals(WakeWordMode.DISABLED, state.mode)
        assertNull(state.error)
    }

    @Test
    fun permissionRevocationImmediatelyDisablesListening() {
        val listening = WakeWordState(
            mode = WakeWordMode.LISTENING_FOR_WAKE,
            microphonePermissionGranted = true,
            consentGranted = true
        )
        val revoked = WakeWordStateReducer.reduce(
            listening, WakeWordEvent.MicrophonePermissionRevoked
        )
        assertEquals(WakeWordMode.ERROR, revoked.mode)
        assertFalse(revoked.microphonePermissionGranted)
    }
}
