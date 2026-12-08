package com.manekdm13.jarvis

/**
 * Pure policy state for the opt-in local wake-word companion.
 *
 * This reducer deliberately does not open the microphone or perform detection.
 * A platform service/detector may drive it only after explicit consent and the
 * Android microphone foreground-service requirements have been satisfied.
 */
internal enum class WakeWordMode {
    DISABLED,
    READY,
    LISTENING_FOR_WAKE,
    CAPTURING_COMMAND,
    PROCESSING,
    SPEAKING,
    PAUSED,
    ERROR
}

internal data class WakeWordState(
    val mode: WakeWordMode = WakeWordMode.DISABLED,
    val microphonePermissionGranted: Boolean = false,
    val consentGranted: Boolean = false,
    val error: String? = null
)

internal sealed interface WakeWordEvent {
    data class EnableRequested(
        val microphonePermissionGranted: Boolean,
        val consentGranted: Boolean
    ) : WakeWordEvent
    data object ForegroundServiceStarted : WakeWordEvent
    data object WakePhraseDetected : WakeWordEvent
    data object CommandCaptured : WakeWordEvent
    data object ReplyStarted : WakeWordEvent
    data object ReplyFinished : WakeWordEvent
    data object PauseRequested : WakeWordEvent
    data object ResumeRequested : WakeWordEvent
    data object StopRequested : WakeWordEvent
    data object MicrophonePermissionRevoked : WakeWordEvent
    data class Failed(val reason: String) : WakeWordEvent
}

/**
 * Enforces the safe lifecycle contract: no wake listening without opt-in,
 * microphone permission, and a successfully started foreground service.
 */
internal object WakeWordStateReducer {
    fun reduce(state: WakeWordState, event: WakeWordEvent): WakeWordState = when (event) {
        is WakeWordEvent.EnableRequested -> {
            if (!event.microphonePermissionGranted || !event.consentGranted) {
                state.copy(
                    mode = WakeWordMode.ERROR,
                    microphonePermissionGranted = event.microphonePermissionGranted,
                    consentGranted = event.consentGranted,
                    error = if (!event.microphonePermissionGranted) {
                        "Microphone permission is required."
                    } else {
                        "Wake-word mode requires explicit consent."
                    }
                )
            } else {
                WakeWordState(
                    mode = WakeWordMode.READY,
                    microphonePermissionGranted = true,
                    consentGranted = true
                )
            }
        }
        WakeWordEvent.ForegroundServiceStarted ->
            if (state.mode == WakeWordMode.READY &&
                state.microphonePermissionGranted && state.consentGranted
            ) state.copy(mode = WakeWordMode.LISTENING_FOR_WAKE, error = null) else state
        WakeWordEvent.WakePhraseDetected ->
            if (state.mode == WakeWordMode.LISTENING_FOR_WAKE ||
                state.mode == WakeWordMode.SPEAKING
            ) {
                // A wake phrase while speaking is an explicit barge-in transition.
                state.copy(mode = WakeWordMode.CAPTURING_COMMAND)
            } else state
        WakeWordEvent.CommandCaptured ->
            if (state.mode == WakeWordMode.CAPTURING_COMMAND) {
                state.copy(mode = WakeWordMode.PROCESSING)
            } else state
        WakeWordEvent.ReplyStarted ->
            if (state.mode == WakeWordMode.PROCESSING) {
                state.copy(mode = WakeWordMode.SPEAKING)
            } else state
        WakeWordEvent.ReplyFinished ->
            if (state.mode == WakeWordMode.SPEAKING) {
                state.copy(mode = WakeWordMode.LISTENING_FOR_WAKE)
            } else state
        WakeWordEvent.PauseRequested ->
            if (state.mode != WakeWordMode.DISABLED && state.mode != WakeWordMode.ERROR) {
                state.copy(mode = WakeWordMode.PAUSED)
            } else state
        WakeWordEvent.ResumeRequested ->
            if (state.mode == WakeWordMode.PAUSED &&
                state.microphonePermissionGranted && state.consentGranted
            ) state.copy(mode = WakeWordMode.READY) else state
        WakeWordEvent.StopRequested ->
            WakeWordState(
                microphonePermissionGranted = state.microphonePermissionGranted,
                consentGranted = state.consentGranted
            )
        WakeWordEvent.MicrophonePermissionRevoked ->
            WakeWordState(
                mode = WakeWordMode.ERROR,
                microphonePermissionGranted = false,
                consentGranted = state.consentGranted,
                error = "Microphone permission was revoked."
            )
        is WakeWordEvent.Failed ->
            state.copy(mode = WakeWordMode.ERROR, error = event.reason.ifBlank { "Wake-word service failed." })
    }
}
