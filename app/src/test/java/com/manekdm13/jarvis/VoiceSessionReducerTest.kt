package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceSessionReducerTest {
    private fun start(): VoiceSessionState {
        val starting = VoiceSessionReducer.reduce(
            VoiceSessionState(),
            VoiceSessionEvent.StartRequested(microphonePermissionGranted = true)
        )
        return VoiceSessionReducer.reduce(starting, VoiceSessionEvent.ServiceReady)
    }

    @Test
    fun microphonePermissionIsRequiredBeforeSessionCanStart() {
        val denied = VoiceSessionReducer.reduce(
            VoiceSessionState(),
            VoiceSessionEvent.StartRequested(microphonePermissionGranted = false)
        )

        assertEquals(VoiceServiceLifecycle.FAILED, denied.lifecycle)
        assertTrue(denied.error.orEmpty().contains("permission", ignoreCase = true))
    }

    @Test
    fun duplicateStartDoesNotResetAnActiveConversation() {
        val active = start().copy(interaction = VoiceInteractionState.SPEAKING)

        val duplicate = VoiceSessionReducer.reduce(
            active,
            VoiceSessionEvent.StartRequested(microphonePermissionGranted = true)
        )

        assertEquals(active, duplicate)
    }

    @Test
    fun backgroundTaskDoesNotInterruptVoiceConversation() {
        val listening = start()
        val working = VoiceSessionReducer.reduce(
            listening,
            VoiceSessionEvent.TaskStarted("task-42")
        )

        assertEquals(VoiceInteractionState.LISTENING, working.interaction)
        assertEquals(setOf("task-42"), working.activeTaskIds)

        val speaking = VoiceSessionReducer.reduce(
            working,
            VoiceSessionEvent.AssistantSpeechStarted
        )
        val taskFinished = VoiceSessionReducer.reduce(
            speaking,
            VoiceSessionEvent.TaskFinished("task-42")
        )

        assertEquals(VoiceInteractionState.SPEAKING, taskFinished.interaction)
        assertTrue(taskFinished.activeTaskIds.isEmpty())
    }

    @Test
    fun bargeInReturnsToListeningWithoutEndingSession() {
        val speaking = start().copy(interaction = VoiceInteractionState.SPEAKING)

        val interrupted = VoiceSessionReducer.reduce(
            speaking,
            VoiceSessionEvent.BargeIn
        )

        assertEquals(VoiceServiceLifecycle.RUNNING, interrupted.lifecycle)
        assertEquals(VoiceInteractionState.LISTENING, interrupted.interaction)
    }

    @Test
    fun stoppingCallDoesNotCancelDurableTasksOrPendingApprovals() {
        val working = start().copy(
            activeTaskIds = setOf("task-1"),
            pendingApprovalIds = setOf("approval-1")
        )
        val stopping = VoiceSessionReducer.reduce(
            working,
            VoiceSessionEvent.StopRequested
        )
        val stopped = VoiceSessionReducer.reduce(
            stopping,
            VoiceSessionEvent.ServiceStopped
        )

        assertEquals(VoiceServiceLifecycle.STOPPED, stopped.lifecycle)
        assertEquals(setOf("task-1"), stopped.activeTaskIds)
        assertEquals(setOf("approval-1"), stopped.pendingApprovalIds)
        assertNull(stopped.error)
    }

    @Test
    fun connectionRecoveryRestoresListeningState() {
        val reconnecting = VoiceSessionReducer.reduce(
            start(),
            VoiceSessionEvent.ConnectionLost
        )
        val restored = VoiceSessionReducer.reduce(
            reconnecting,
            VoiceSessionEvent.ConnectionRestored
        )

        assertEquals(VoiceInteractionState.RECONNECTING, reconnecting.interaction)
        assertEquals(VoiceInteractionState.LISTENING, restored.interaction)
        assertEquals(VoiceServiceLifecycle.RUNNING, restored.lifecycle)
    }
}
