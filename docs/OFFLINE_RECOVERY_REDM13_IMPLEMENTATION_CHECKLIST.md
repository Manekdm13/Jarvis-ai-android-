# JARVIS offline AI, restart recovery, and Redmi 13 validation

This is an implementation checklist, not a claim that these features are already shipped. Keep `main` stable and deliver each section in a small PR with CI evidence.

## Device target and constraints

- Target device: Redmi Note 13 4G (Snapdragon 685), Android 15 / HyperOS.
- User-reported physical RAM: 8 GB. The advertised 8 GB memory extension is storage-backed and must not be counted as physical RAM for model sizing.
- Keep the model optional and downloadable by the user; do not bundle a multi-gigabyte model in the APK.
- First model experiment: a small 1B-class instruct model in 4-bit quantization. Test a 2B-class candidate only if measured peak memory, thermal behavior, and latency leave safe headroom.
- Evaluate Android-compatible native runtimes (for example, llama.cpp JNI) behind an interface. Do not select or add a runtime dependency until a clean Android build, ABI coverage, license review, and device benchmark are recorded.

## Offline AI implementation sequence

1. **Runtime seam:** introduce a local inference interface with explicit model state: NOT_DOWNLOADED, DOWNLOADING, READY, LOADING, BUSY, FAILED. The interface must support cancellation and return typed failures; it must not expose raw model paths to UI code.
2. **Model lifecycle:** download only from a trusted, pinned source; verify SHA-256 before use; write to app-private storage via a temporary file and atomic rename; support resume/retry and delete-model control. Never put model binaries or user prompts in Git.
3. **Routing:** preserve the existing Cloudflare gateway as online primary. When offline or the online request times out, route to local inference only if a compatible model is READY. Bound retries and avoid retrying both providers indefinitely. Show whether the response came from online or local AI.
4. **Offline-safe context:** retrieve only locally stored conversation/profile memory when offline. Do not silently queue private messages for later upload. Clearly label any tools requiring network as unavailable.
5. **User controls:** provide Online / Offline / Auto mode, model download/delete, current model status, and a low-memory fallback message. Default to Auto only after local model download; otherwise use online mode.
6. **Tests before device claim:** fake-runtime routing tests for online success, network loss, timeout, missing model, model load failure, cancellation, and local response; verify secrets and prompt text are absent from logs.

## WorkManager process-death and reboot recovery

- Keep the task ledger as source of truth; WorkManager is the scheduler, not the task database.
- Every task needs a stable unique work name/idempotency key. Use unique work with KEEP/REPLACE only according to the task's documented semantics.
- On app start, reconcile ledger state with WorkManager state. Recover eligible queued/running tasks without duplicating work; mark unrecoverable work with a visible failure reason.
- Persist approval as a durable, task-scoped checkpoint. A restart must not turn a denied, cancelled, or expired approval into permission to execute.
- Add instrumentation that schedules delayed work, kills the app process (not merely Activity recreation), relaunches, and verifies the same task ID/state and no duplicate execution.
- Add reboot validation with a real device: schedule eligible work, reboot, unlock the device, then confirm one recovery and correct task state. Do not claim reboot coverage from a simulated ledger test alone.
- Test cancellation racing with worker completion; late results must not overwrite CANCELLED.

## Permission-gated Android controls

- At launch and when returning from Settings, read the actual Accessibility and Notification Listener grant state; never show a static enabled status.
- For each action, verify required service/permission immediately before execution. If missing or revoked, stop and explain the exact Settings destination.
- Keep the action allowlist narrow. Require a fresh, visible one-time approval for each consequential action; deny/cancel must be terminal for that request.
- Instrument grant, denial, revocation, service-disabled, stale approval, and cancellation paths. No permission bypass or silent background control.

## Redmi 13 physical test checklist

Record device model, Android/HyperOS version, app version, commit SHA, test date, and result. Do not record personal notification contents.

- [ ] Install the signed APK over the currently installed JARVIS and confirm package identity/signature permits upgrade.
- [ ] Launch, chat online, interrupt voice output, and verify connection/provider status is truthful.
- [ ] Open Remember; restart the app and verify saved conversation/profile memory remains readable and can be cleared.
- [ ] Enable and disable Accessibility and Notification Listener in Android Settings; verify JARVIS reflects each change.
- [ ] Approve one supported harmless action; deny another; cancel a pending action; verify no action runs after denial/cancellation.
- [ ] Schedule a delayed task, force-stop only after scheduling, relaunch, and verify ledger/work reconciliation.
- [ ] Reboot, unlock, and verify eligible work resumes once without duplicate side effects.
- [ ] Download the small local model, enable Airplane mode, complete a local chat, and verify it is labeled Offline/Local.
- [ ] Remove the model and verify offline mode reports model unavailable rather than claiming AI is working.
- [ ] Observe memory pressure, heat, and battery during a short local inference session; stop if the OS kills JARVIS or the phone becomes excessively hot.

A checklist item is complete only with a result and evidence; emulator/CI results do not replace physical Redmi 13 checks.
