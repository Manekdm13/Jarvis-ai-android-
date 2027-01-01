# JARVIS on-device language model

## Current compact model

- Runtime: Google LiteRT-LM Android Kotlin API, pinned to `0.21.0`.
- Model: `litert-community/Qwen3-0.6B`, dynamic INT4 block-32 artifact.
- Artifact: `Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm`.
- Immutable Hugging Face revision: `8d42ab5f1db14cad987fac57aeb17d070f9e180d`.
- Expected size: `343490560` bytes.
- Expected SHA-256: `bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0`.
- Model license: Apache-2.0 (see the [model card](https://huggingface.co/litert-community/Qwen3-0.6B)).
- The model is downloaded only after an explicit user action and is stored in the app's private internal files directory. It is not bundled into the APK.

## Runtime and safety decisions

- Use the CPU backend as the compatibility baseline. GPU/NPU acceleration is not enabled until it is qualified on the target device.
- Initialize the LiteRT engine on an IO dispatcher and reuse one engine. Before loading, require at least 2.75 GB of currently available memory and reject Android low-memory state; this conservative guard is informed by the model card's roughly 1.9 GiB Pixel 8a CPU peak, not a Redmi measurement. Create a fresh conversation for each turn so app-persisted history is supplied once, context does not grow without bound, and per-turn native resources are closed.
- Serialize inference through a mutex. On coroutine cancellation, call LiteRT's `cancelProcess()` before closing the conversation.
- Verify exact byte count and SHA-256 before atomically moving a completed download into place. Network interruptions and coroutine cancellation retain the private `.part` prefix for a later explicit resume. Each resume validates the exact HTTP `Content-Range`, rehashes every existing prefix byte, and still requires the full pinned size and SHA-256 before atomic promotion. Invalid ranges, oversized data, and digest mismatches discard the partial file; a partial file is never treated as an installed model.
- Restrict redirects to HTTPS Hugging Face/Xet delivery hosts. The pinned digest remains the integrity authority for the model bytes.
- Offline-only mode is enforced at shared JARVIS-owned network boundaries. It blocks new gateway AI, browser research, cloud TTS, device pairing/dispatch/reconciliation, and model downloads; switching modes disconnects tracked in-flight gateway, device, and model-download requests. Switching to Offline-only also stops active cloud PCM playback and restarts the current utterance through Android TTS only if a local English or Urdu voice is installed. An already-installed local model remains usable without network access. Downloading the model is an explicit user action and requires leaving offline-only mode. Android on-device TTS is used only when a local English or Urdu voice is installed; otherwise speech output is unavailable. Voice recognition requires Android's on-device recognizer and fails closed if unavailable; it never falls back to network recognition. Switching to offline-only stops an active voice call so it can be restarted with the on-device recognizer.
- Never execute model tool calls automatically. The local model is currently a text-response provider and has no direct Android action privileges.

## Voice behavior in offline-only mode

The existing user-started voice session now selects Android's on-device SpeechRecognizer on API 31+ and stops rather than falling back to a network recognizer when unavailable. If offline-only is enabled during a voice call, the active call is stopped and must be restarted. Speech output uses a local English or Urdu TTS voice only when one is installed. This does not yet implement an always-on wake word, a standalone offline ASR engine, or a full-duplex voice pipeline.

## Qualification limits

This is the compact local foundation, not a claim of parity with a large cloud model. The model card's device benchmarks were collected on other phones and are not evidence of performance on the Redmi Note 13 4G. Before enabling it by default for all users, qualify the target phone for:
- cold/warm engine initialization and time-to-first-token;
- peak native and total process memory, low-memory recovery, and thermal throttling;
- sustained generation, cancellation, process death, and conversation recovery;
- English and Urdu quality, instruction following, hallucination rate, and refusal behavior;
- battery drain, storage pressure, and HyperOS background restrictions.

A larger local model may improve answer quality but requires a separate memory/latency qualification. Do not silently replace this compact model with a larger artifact or claim target-device readiness without measurements.


## Offline model quality and device qualification

The pinned Qwen3-0.6B LiteRT artifact is a small, CPU-oriented compatibility baseline, not evidence of cloud-model parity or production-grade reasoning quality. Qwen's model card describes the 0.6B family as multilingual, but that does not establish reliable Urdu performance for JARVIS's prompts, tool routing, long-context recall, or safety-sensitive decisions. The app must describe local answers as local-model output and must not claim online-level capability.

A larger LiteRT candidate exists: Qwen3-1.7B dynamic INT4 (Qwen3-1.7B_dynamic_wi4b32_afp32.litertlm, approximately 932 MB). The upstream model card reports CPU peak resident memory in the approximate 2.8–3.1 GiB range for an earlier artifact on Pixel 8a, and 3.25–3.46 GiB for a newer artifact on Pixel 8a / Galaxy S26. These are not Redmi Note 13 4G measurements. Do not switch the production pin based on parameter count or file size alone; the larger candidate may exceed the device's available memory under HyperOS.

Before choosing a production offline model, compare the pinned 0.6B and 1.7B candidates on the actual Redmi Note 13 4G with a fixed English/Urdu evaluation set. Record model revision and SHA-256, cold-start time, time-to-first-token, decode tokens/second, peak PSS/RSS, available RAM before/after, thermal state, battery drain, crash/recovery behavior, factual accuracy, instruction adherence, hallucination rate, and safe refusal behavior. Include multi-turn memory, dates/numbers, Urdu script and Roman Urdu, tool-selection requests, and adversarial prompts. Keep the 0.6B model as the current low-footprint candidate until that comparison is complete; do not market it as a high-quality offline replacement for the online models.


Model/API references: [Qwen3-0.6B model card](https://huggingface.co/Qwen/Qwen3-0.6B), [LiteRT Community Qwen3-1.7B model card and measured memory table](https://huggingface.co/litert-community/Qwen3-1.7B), and [LiteRT-LM Kotlin Android API](https://developers.google.com/edge/litert-lm/android).

The Android instrumentation suite includes `LocalModelDeviceQualificationTest`. It never downloads a model: it skips only when the pinned model file is absent, fails if an installed model is corrupt or the device is below the RAM policy, and logs English/Urdu inference latency, available RAM, PSS, battery percentage, and thermal status. Run it on the target phone only after the owner explicitly authorizes installation and the model has been downloaded through the app.


## Native runtime ownership and cancellation

LiteRT-LM is process-owned, not Activity-owned. All Engine and Conversation operations use one process-wide single-thread dispatcher and operation lock. Provider leases protect the engine across Activity recreation. Streaming uses LiteRT-LM's native `MessageCallback`; cancellation calls `cancelProcess()` and waits for the terminal callback before closing the Conversation. The Kotlin Flow adapter's empty `awaitClose {}` path does not stop the native stream when a collector is cancelled; see upstream [LiteRT-LM issue #2718](https://github.com/google-ai-edge/LiteRT-LM/issues/2718). If native completion is not confirmed within the bounded wait, the Conversation remains owned by the process runtime and later turns/shutdown are blocked from closing the Engine underneath an active native stream. Failed Engine initialization is never followed by `close()`, as required by the LiteRT-LM lifecycle contract.

Authenticated gateway, device-pairing, model-download and update-metadata connections reject automatic redirects. Model downloads validate each redirect hop against the exact documented Hugging Face delivery-host set. Update metadata is bounded, the release asset URL/version/digest are checked, and the downloaded APK must match the package/version, have a strictly increasing version code, and preserve the installed signing identity (including a verified signing-certificate lineage). Update checks and transfers are blocked/cancelled when Offline-only mode is active.

## Known upstream native-stream hang qualification risk

LiteRT-LM 0.21.0 has an open upstream report of intermittent Android CPU inference stalls in which no token, `onDone`, or `onError` callback arrives: [google-ai-edge/LiteRT-LM issue #5289](https://github.com/google-ai-edge/LiteRT-LM/issues/5289). The report used a larger Gemma 4 E2B artifact on a Redmi K70, so it does not prove the same failure occurs with JARVIS's smaller Qwen3-0.6B model or on the Redmi Note 13 4G. It is nevertheless directly relevant to the runtime version and Android CPU backend.

JARVIS therefore uses the native callback API, imposes a 180-second turn deadline, requests native cancellation, and waits up to 15 seconds for terminal callback confirmation. If the callback never arrives, it deliberately retains the native Conversation and blocks later inference/shutdown from closing resources underneath a possibly active native call. This is a safety containment strategy, **not guaranteed recovery**: a permanently wedged native session may require the owner to force-stop and restart JARVIS. Target-device qualification must include repeated long sessions, cancellation, background/foreground transitions, and process restart after a stalled turn. Capture logcat/bugreport evidence before restarting when possible.
