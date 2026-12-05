# JARVIS persistent voice-call architecture

## Goal

Provide a natural, continuous, interruptible voice conversation that remains active when the user leaves the chat screen, while JARVIS performs independent background work and reports progress through the same conversation.

This is a staged engineering plan, not a claim that persistent listening or full-duplex audio already works.

## Current baseline (PR #67 voice-service foundation plus durable-inbox follow-up)

- `JarvisVoiceSessionService` owns SpeechRecognizer in a microphone foreground service, with an ongoing notification and explicit Stop action.
- `MainActivity` receives package-scoped events while attached; Activity destruction no longer explicitly stops the service.
- Voice transcripts are now persisted first in an AES-GCM/Android-Keystore encrypted inbox. The Activity drains pending transcripts when it is attached and acknowledges each only after handing it to the conversation callback.
- The encrypted inbox is bounded to 100 pending events. If storage is unreadable or full, the service reports an error rather than silently discarding or overwriting queued content.
- Recognition is restarted after utterances and uses a speaker-echo heuristic; it is not a true streaming, full-duplex audio pipeline.
- The existing WorkManager task engine and encrypted task ledger provide a separate durable execution path, but the current worker is restricted to research, planning, reasoning, and drafting.
- Durable transcript delivery is not the same as background AI execution: when the Activity is detached, queued speech is stored but is not yet answered until a conversation handler is attached again.

## Target interaction

1. User starts a voice call from a visible JARVIS activity after granting microphone permission.
2. JARVIS starts a user-visible microphone foreground service and immediately shows a persistent notification with a clear stop action and microphone-active state.
3. The voice session continues when the user switches apps or locks the screen, subject to Android/OEM policy and user permissions.
4. The user can speak naturally while JARVIS is speaking. New user speech interrupts playback (barge-in), cancels only the current response when appropriate, and is transcribed without feeding JARVIS's own speaker audio back as user input.
5. The session maintains one ordered conversation history across turns, including voice and typed messages. It supports English and Urdu, with language-aware recognition and voice selection.
6. A task request is handed to a durable task coordinator/WorkManager independently of the microphone loop. JARVIS acknowledges it, keeps listening, and sends task progress/completion back into the same conversation. A slow task must never block the audio thread or stop recognition.
7. If a task needs a sensitive or irreversible action, it enters a visible approval checkpoint. No sending, posting, purchasing, deleting, placing calls, or sharing private data happens without fresh approval.
8. Ending the call stops microphone capture and the foreground service, releases audio resources, and leaves any explicitly accepted durable task running independently.

## Architecture boundaries

- **VoiceSessionService:** owns the active microphone session, audio focus, notification, and lifecycle. It must not own UI state or run long AI/network calls on the audio thread.
- **Voice transport / audio pipeline:** separates capture, VAD/endpointing, transcription, playback, and barge-in cancellation. Keep interfaces replaceable so a streaming speech provider can be added without rewriting task orchestration.
- **Conversation coordinator:** serializes user/assistant turns, persists messages, handles cancellation and session state, and routes typed and spoken input through the same path.
- **Task coordinator:** creates durable task records and WorkManager jobs; streams state updates back to the conversation using a stable task ID. Tasks must continue if the Activity is recreated.
- **Approval broker:** represents pending approvals as durable, explicit checkpoints. A voice-only “yes” must be bound to the exact pending action and expire; destructive or externally visible actions require a clear confirmation prompt.

## Android platform and privacy constraints

- Declare `FOREGROUND_SERVICE` and `FOREGROUND_SERVICE_MICROPHONE`, and a service with `android:foregroundServiceType="microphone"` only when the implementation actually captures audio.
- Start the microphone service from a visible activity after `RECORD_AUDIO` permission is granted. Android 14+ applies while-in-use permission checks; do not attempt to start microphone capture from a boot receiver or arbitrary background context.
- Show an ongoing notification while the microphone is active, with an immediate stop action and truthful state.
- Do not secretly record, hide microphone use, bypass permission prompts, or restart microphone capture after the user stops it or revokes permission.
- “Always available” means the user can keep an explicitly started session alive while Android permits it. It cannot be guaranteed after force-stop, permission revocation, device shutdown, or OEM process termination.
- Wake-word detection is a separate later milestone. It must be opt-in, low-power, on-device where feasible, and visibly disclosed. A continuous cloud stream is not an acceptable substitute for a low-power wake-word detector.

## Implementation sequence

### Phase 1 — lifecycle-safe session foundation
- Add a dedicated microphone foreground service with notification channel, start/stop actions, explicit state, and permission-safe startup.
- Add a bound/event interface so Activity recreation does not own the microphone lifecycle.
- Add unit/instrumentation tests for start, stop, duplicate start, permission denial, notification stop, Activity recreation, and cleanup.
- Keep the current recognizer behind a replaceable adapter initially; do not claim full-duplex quality.

### Phase 1b — durable transcript handoff (implemented in follow-up draft)
- Persist each recognized utterance in an encrypted Android-Keystore-backed inbox before notifying the Activity.
- Drain pending utterances when the Activity attaches or the user reconnects the voice call; acknowledge only after the conversation callback accepts the utterance.
- Keep the inbox bounded and fail visibly rather than overwriting unreadable or full pending data.
- Instrument fresh-instance recovery and acknowledgement behavior.
- Remaining limitation: while the Activity is detached there is no background conversation coordinator consuming the inbox or generating replies. Queued transcripts are delivered when the conversation handler returns.

### Phase 2 — conversational audio quality
- Introduce audio capture/playback coordination, voice activity detection or reliable endpointing, echo cancellation/noise suppression where supported, and interruption tests.
- Avoid starting a new SpeechRecognizer while the previous recognizer is still active; serialize recognizer lifecycle.
- Add Urdu/English recognition tests and language selection behavior.
- Measure latency and recovery on the Redmi Note 13 4G.

### Phase 3 — concurrent task conversation
- Route voice and typed messages through one conversation coordinator.
- Keep task execution on WorkManager; add task events/progress to the active conversation without blocking listening.
- Support follow-up questions about an in-progress task and multiple task IDs.
- Enforce approval checkpoints for consequential operations and test denial, expiry, duplicate confirmation, and process-death recovery.

### Phase 4 — wake phrase and device resilience
- Evaluate a small on-device wake-word engine and power cost on the target Redmi device.
- Add explicit opt-in, sensitivity controls, false-positive/false-negative measurement, and notification/status indicator.
- Test screen-off, app switching, battery saver, reboot, force-stop, permission revocation, and HyperOS background restrictions. Document cases Android intentionally prevents.

## Acceptance criteria (must be evidenced by tests)

- Starting a call from the foreground creates one microphone service and one ongoing notification.
- A second start does not create duplicate capture sessions.
- Stopping from the app or notification stops capture and releases audio resources.
- Rotating/recreating the Activity does not terminate the active session or duplicate recognition.
- A user utterance can interrupt TTS and be handled as a new turn without echo loops.
- A slow background task does not block listening, speaking, or a follow-up question.
- Task progress and completion appear in the same conversation after Activity recreation.
- Pending approvals survive recreation, are tied to one exact action, and cannot be reused.
- Permission denial, service-start restrictions, network loss, recognizer errors, and process death produce truthful recoverable states.
- Physical validation is completed on Redmi Note 13 4G before claiming device readiness.

## Non-goals for the first milestone

- No hidden 24/7 recording or permission bypass.
- No automatic microphone start at boot.
- No autonomous execution of consequential phone/account actions.
- No APK release before CI, instrumentation, and physical-device validation.


### Phase 3a — durable task-to-conversation event handoff (implementation in progress)
- Background workers append start, approval-required, completion, and terminal-failure updates to an encrypted, bounded device-local outbox.
- The Activity drains these events when the conversation handler is attached and when a worker broadcasts that new events are available. Events are acknowledged only after the update is persisted to encrypted conversation history.
- If the Activity is detached or process is unavailable, task updates remain queued and are delivered on the next attach. Task execution remains in WorkManager and does not block microphone recognition.
- This first slice reports lifecycle milestones, not token-by-token model reasoning or percentage completion. Fine-grained progress requires provider/task-stage instrumentation and is not claimed here.
