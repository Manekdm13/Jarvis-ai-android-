package com.manekdm13.jarvis

/**
 * UI-independent state model for a persistent JARVIS voice session.
 *
 * Conversation audio and durable background tasks are deliberately orthogonal:
 * starting or finishing a task must never stop microphone listening or playback.
 */
internal enum class VoiceServiceLifecycle {
    STOPPED,
    STARTING,
    RUNNING,
    STOPPING,
    FAILED
}

internal enum class VoiceInteractionState {
    IDLE,
    LISTENING,
    TRANSCRIBING,
    THINKING,
    SPEAKING,
    RECONNECTING
}

internal data class VoiceSessionState(
    val lifecycle: VoiceServiceLifecycle = VoiceServiceLifecycle.STOPPED,
    val interaction: VoiceInteractionState = VoiceInteractionState.IDLE,
    val activeTaskIds: Set<String> = emptySet(),
    val pendingApprovalIds: Set<String> = emptySet(),
    val error: String? = null
)

internal sealed interface VoiceSessionEvent {
    data class StartRequested(val microphonePermissionGranted: Boolean) : VoiceSessionEvent
    data object ServiceReady : VoiceSessionEvent
    data object UserSpeechDetected : VoiceSessionEvent
    data object UserUtteranceReceived : VoiceSessionEvent
    data object AssistantThinking : VoiceSessionEvent
    data object AssistantSpeechStarted : VoiceSessionEvent
    data object AssistantSpeechFinished : VoiceSessionEvent
    data object BargeIn : VoiceSessionEvent
    data class TaskStarted(val taskId: String) : VoiceSessionEvent
    data class TaskFinished(val taskId: String) : VoiceSessionEvent
    data class ApprovalRequested(val approvalId: String) : VoiceSessionEvent
    data class ApprovalResolved(val approvalId: String) : VoiceSessionEvent
    data object ConnectionLost : VoiceSessionEvent
    data object ConnectionRestored : VoiceSessionEvent
    data object StopRequested : VoiceSessionEvent
    data object ServiceStopped : VoiceSessionEvent
    data class Failed(val reason: String) : VoiceSessionEvent
}

internal object VoiceSessionReducer {
    fun reduce(
        state: VoiceSessionState,
        event: VoiceSessionEvent
    ): VoiceSessionState = when (event) {
        is VoiceSessionEvent.StartRequested -> {
            if (state.lifecycle != VoiceServiceLifecycle.STOPPED &&
                state.lifecycle != VoiceServiceLifecycle.FAILED
            ) state
            else if (!event.microphonePermissionGranted) {
                state.copy(
                    lifecycle = VoiceServiceLifecycle.FAILED,
                    interaction = VoiceInteractionState.IDLE,
                    error = "Microphone permission is required to start a voice call."
                )
            } else {
                state.copy(
                    lifecycle = VoiceServiceLifecycle.STARTING,
                    interaction = VoiceInteractionState.IDLE,
                    error = null
                )
            }
        }
        VoiceSessionEvent.ServiceReady ->
            if (state.lifecycle == VoiceServiceLifecycle.STARTING) {
                state.copy(
                    lifecycle = VoiceServiceLifecycle.RUNNING,
                    interaction = VoiceInteractionState.LISTENING,
                    error = null
                )
            } else state
        VoiceSessionEvent.UserSpeechDetected -> state.whenRunning {
            copy(interaction = VoiceInteractionState.TRANSCRIBING)
        }
        VoiceSessionEvent.UserUtteranceReceived -> state.whenRunning {
            copy(interaction = VoiceInteractionState.THINKING)
        }
        VoiceSessionEvent.AssistantThinking -> state.whenRunning {
            copy(interaction = VoiceInteractionState.THINKING)
        }
        VoiceSessionEvent.AssistantSpeechStarted -> state.whenRunning {
            copy(interaction = VoiceInteractionState.SPEAKING)
        }
        VoiceSessionEvent.AssistantSpeechFinished,
        VoiceSessionEvent.BargeIn -> state.whenRunning {
            copy(interaction = VoiceInteractionState.LISTENING)
        }
        is VoiceSessionEvent.TaskStarted ->
            if (event.taskId.isBlank()) state
            else state.copy(activeTaskIds = state.activeTaskIds + event.taskId)
        is VoiceSessionEvent.TaskFinished ->
            state.copy(activeTaskIds = state.activeTaskIds - event.taskId)
        is VoiceSessionEvent.ApprovalRequested ->
            if (event.approvalId.isBlank()) state
            else state.copy(pendingApprovalIds = state.pendingApprovalIds + event.approvalId)
        is VoiceSessionEvent.ApprovalResolved ->
            state.copy(pendingApprovalIds = state.pendingApprovalIds - event.approvalId)
        VoiceSessionEvent.ConnectionLost -> state.whenRunning {
            copy(interaction = VoiceInteractionState.RECONNECTING)
        }
        VoiceSessionEvent.ConnectionRestored -> state.whenRunning {
            copy(interaction = VoiceInteractionState.LISTENING)
        }
        VoiceSessionEvent.StopRequested ->
            if (state.lifecycle == VoiceServiceLifecycle.RUNNING ||
                state.lifecycle == VoiceServiceLifecycle.STARTING
            ) state.copy(
                lifecycle = VoiceServiceLifecycle.STOPPING,
                interaction = VoiceInteractionState.IDLE
            ) else state
        VoiceSessionEvent.ServiceStopped ->
            if (state.lifecycle == VoiceServiceLifecycle.STOPPING ||
                state.lifecycle == VoiceServiceLifecycle.STARTING
            ) state.copy(
                lifecycle = VoiceServiceLifecycle.STOPPED,
                interaction = VoiceInteractionState.IDLE,
                error = null
            ) else state
        is VoiceSessionEvent.Failed ->
            state.copy(
                lifecycle = VoiceServiceLifecycle.FAILED,
                interaction = VoiceInteractionState.IDLE,
                error = event.reason.ifBlank { "Voice session failed." }
            )
    }

    private inline fun VoiceSessionState.whenRunning(
        transform: VoiceSessionState.() -> VoiceSessionState
    ): VoiceSessionState =
        if (lifecycle == VoiceServiceLifecycle.RUNNING) transform() else this
}
