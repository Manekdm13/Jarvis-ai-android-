# Offline on-device language model

## Design goal

Keep one JARVIS Android application and use the strongest practical local model that can be safely loaded on the Redmi Note 13 4G. Embedded Python remains the bounded local tool/orchestration layer from draft PR #376. Kotlin + LiteRT-LM owns language-model inference. Native Kotlin continues to own Android permissions, approvals, storage, Accessibility and all device actions.

## Selected high-quality model

- Model: `litert-community/Qwen3-1.7B`
- Runtime artifact: `Qwen3_1.7B.litertlm`
- Precision: dynamic INT8 weights with FP32 activations and GPU-composite graph optimizations
- Artifact revision: `ebb4eef4c07c0ecf019fa3cf7b501771d44ca21f`
- Expected file size: 1,754,890,240 bytes (about 1.63 GiB)
- SHA-256: `e40599625f3e446d6522674586a40566d6a3a117af608f6e9ea46ac86d326461`
- License: Apache-2.0
- Runtime: LiteRT-LM Android/Kotlin 0.21.0
- Initial context budget: 2,048 tokens
- Output budget: 384 tokens, with a bounded 128-token Qwen3 thinking budget

The model file is not bundled in the APK. It is downloaded only after the owner deliberately presses Download in Settings. Downloads use an immutable model revision, pinned length and SHA-256. JARVIS writes to an app-private temporary file. Interrupted downloads are retained only as untrusted resume state; the next attempt re-hashes the prefix and resumes with an exact HTTP Range/Content-Range check (or restarts if the server ignores Range). Oversized data, invalid ranges, and hash mismatches are discarded. JARVIS synchronizes the completed file and atomically installs it only after the full pinned SHA-256 matches. The downloader reserves the remaining byte count plus 256 MiB of internal storage.

After an app-process restart, a size-matching model is reported as **verification required**, not ready or trusted. Auto and Offline-only may enter the provider only to perform the full pinned SHA-256 check; the provider initializes LiteRT-LM or produces tokens only after that check succeeds. A hash mismatch leaves the model failed and blocks inference until the owner explicitly repairs it. The digest is not recalculated for every chat message within the same process. While the engine is open, the app-private model file cannot be replaced through the model manager.

## Why INT8 and not a smaller INT4 model

The selected 1.7B INT8 model is a better quality/performance compromise than the previous 0.6B INT4 candidate. The model card reports a random 100-question MMLU sample of 72 for its INT8 model, close to 70 for the original BF16 model, while its mixed INT4 sibling scored 64. This is a small model-card sample, not a broad independent evaluation, but it supports choosing INT8 when answer quality is the priority.

The model card also reports CPU peak RSS of approximately 3.25 GiB on Pixel 8a and 3.41–3.46 GiB on Galaxy S26 for a 1,355-token prompt, 256 decoded tokens and a 2,048-token KV cache. Those are measurements on other phones, not a Redmi Note 13 4G guarantee. The exact CPU decode speed on the Redmi is unknown until tested there.

## Redmi-specific runtime strategy

Xiaomi lists the Redmi Note 13 4G with Snapdragon 685, Adreno 610 and 8 GB physical LPDDR4X RAM. The device's "8 GB memory extension" is virtual memory and is not treated as model RAM.

Runtime admission policy:
- Require at least 6 GiB in Android's `ActivityManager.MemoryInfo.totalMem` field (kernel-accessible RAM), then try the LiteRT-LM GPU backend when Android reports at least 2 GiB in `availMem` and is not in low-memory state. The selected artifact has a GPU-composite path.
- If GPU initialization fails, attempt the LiteRT CPU backend only when Android still reports at least 4 GiB in `availMem` and is not in low-memory state.
- If GPU inference fails after initialization, close the GPU engine and retry once on CPU under the same RAM gate. Out-of-memory and missing-native-library failures are handled as controlled fallback/error cases, not reported as successful inference.
- If neither path is safe, fail closed with a clear instruction to close memory-heavy apps and retry; do not rely on swap/virtual RAM to force model loading.

The CPU fallback uses four threads and is reported as the generic `CPU (LiteRT CPU)` backend; JARVIS does not assume a particular CPU acceleration delegate from the public `Backend.CPU` selection. LiteRT-LM v0.21.0 ships an experimental YNNPACK backend on Android and enables it by default for supported models, while the exact delegate used by this pinned Qwen3 artifact still requires runtime/device evidence. Both paths use a 2,048-token context window and bounded output/reasoning budgets. `totalMem` represents memory accessible by the kernel; the Android documentation describes it as total system RAM, so the advertised memory-extension/swap figure is not substituted for this hardware floor. `availMem` is an OS estimate rather than an absolute guarantee; Android notes that some reported available memory is still in use and needed by the system. See the [Android MemoryInfo reference](https://developer.android.com/reference/android/app/ActivityManager.MemoryInfo). The GPU path may use substantially less process memory, but compatibility with the Adreno 610 driver is still to be confirmed on the physical phone. The CPU path is the compatibility fallback, not a speed guarantee.

The native inference engine is kept resident while JARVIS is actively using Offline-only mode, avoiding a cold start for every turn. When a cloud response succeeds or the user selects Auto/Online-only, JARVIS closes the local engine and returns that RAM to Android. The downloaded, hash-verified model file remains in private storage and can be reloaded later without another download.

## App-wide Offline-only network boundary

Offline-only is enforced beyond the chat router. JARVIS blocks its gateway-backed AI responses, browser/research tools, cloud text-to-speech, gateway health tests, app-update checks/downloads, paired-device/host operations, remote mission synchronization, owner-approved remote actions and WorkManager-backed network research. Switching into Offline-only stops voice capture and speech playback, cancels JARVIS-owned background/browser work, and pauses any in-progress task back to **Planned** while clearing its one-time background approval/lease. Switching back to Auto/Online does **not** restart these tasks; the user must review and start or approve them again.

For voice, Offline-only requires Android's on-device speech recognizer (Android 12/API 31 or newer, with a supported offline language pack) and an installed non-network English Android TTS voice. If those components are unavailable or report network/language/server errors, JARVIS stops voice recognition or returns text instead of silently switching to a network service. Typed chat and local phone actions remain available.

The only JARVIS-owned network operation permitted while Offline-only is selected is the model download explicitly started by the owner from Settings. The initial connection accepts only HTTPS to the exact pinned Hugging Face model revision and artifact path. Automatic redirects are disabled: JARVIS validates each redirect hop before opening its socket, requires HTTPS on the default/443 port with no user-info or fragment, allows only the initial artifact URL or the exact CDN/Xet hostnames listed in Hugging Face's official documentation, and stops after five redirects. The allowlist currently includes `cas-server.xethub.hf.co`, `cas-server.xethub-eu.hf.co`, `transfer.xethub.hf.co`, `transfer.xethub-eu.hf.co`, `us.aws.cdn.hf.co`, `us.gcp.cdn.hf.co`, `cdn-lfs-us-1.hf.co`, and `cdn-lfs-eu-1.hf.co`. No Authorization or Cookie headers are forwarded between hops. An unknown host, HTTP downgrade, credentials in a URL, malformed/missing Location or redirect loop is rejected before another socket is opened. The final artifact bytes are still untrusted until the exact expected size and SHA-256 pass before atomic installation. This exception is limited to this one model artifact; it is not a general network permission and does not enable gateway, browser, speech, pairing, updater or worker traffic.

An explicitly started model download is allowed to continue as this one setup exception even when Offline-only is selected. Other JARVIS-managed requests already transmitted before a mode switch cannot be recalled, but JARVIS blocks new non-exempt requests and cancels its managed background work. The phone's other applications and websites that the owner opens remain outside JARVIS's network boundary and may still use the internet.

## Routing and quality policy

A fresh installation defaults to **Offline-only** so chat and background work do not contact a cloud provider or consume its API tokens unless the owner explicitly selects Auto or Online-only. An existing saved choice is preserved across upgrades. An unreadable or unrecognized saved value also fails closed to Offline-only.

- **Auto:** use the stronger online gateway first when configured, preserving answer quality. If the gateway is unavailable and the verified local model is ready, fall back to on-device Qwen3. If no gateway is configured, a ready local model can answer directly.
- **Online only:** use the configured online gateway and never load or call the local model.
- **Offline only:** use local Qwen3 and never contact the gateway. Browser research is explicitly unavailable offline.

The phone-local model is the self-contained offline path. The online gateway remains an optional stronger route for difficult research, large-context tasks and requests requiring current information, and is used only when local inference is unavailable or explicitly selected. Offline-only guarantees no gateway access.

## Repeated use and token costs

Offline-only has no daily request counter, subscription allowance, or per-message cloud token charge: each chat turn is generated by the downloaded Qwen3 model on the phone. The owner can send repeated requests without consuming OpenAI/ChatGPT API tokens. The practical limits are available RAM, storage for the model, battery, heat, and local inference speed.

The model still has **per-turn** limits: a 2,048-token context window and up to 384 generated output tokens (with a bounded 128-token Qwen3 thinking budget). Those are runtime/quality limits for an individual answer, not a daily or monthly allowance. Longer conversations are bounded by the app's prompt/history compaction.

Auto uses the configured gateway first when available, so online turns can consume that provider's token quota or incur its charges before local fallback. Online-only always uses the configured provider. This provider billing is separate from a ChatGPT app subscription; Offline-only avoids those cloud chat requests entirely. Live web research, cloud services and online-only features remain unavailable in Offline-only mode.


## Qwen3 reasoning-channel safety

The pinned artifact's current model card says it carries the official Qwen3 configuration and routes reasoning to the `thought` channel. JARVIS nevertheless declares that channel explicitly using the `<think>` / `</think>` delimiters in `ConversationConfig.channels`, together with a 128-token thinking budget. This is a defensive guarantee against older/channel-less community bundles; LiteRT-LM [issue #3415](https://github.com/google-ai-edge/LiteRT-LM/issues/3415) documents why a missing channel can cause the budget to be ignored and reasoning to leak into ordinary text content. LiteRT-LM stores reasoning in `Message.channels["thought"]`; JARVIS reads only the message's ordinary content for the final answer, so internal reasoning is not displayed. A unit test locks the channel name and delimiters.

JARVIS Settings also exposes a **Run on-device model test** action after installation. It makes two local-only requests: a cold-start marker response and a warm arithmetic check. The report records which backend actually ran, cold and warm elapsed time, process PSS before/peak/after (sampled during inference), Android-reported total RAM, available RAM before/minimum/after, and whether Android reported low memory during the run. It does not contact the gateway. This is a functional smoke test, not a full device qualification: its report explicitly says qualification is not established and that sustained GPU frame pacing, thermal throttling and battery endurance were not measured.

## Research findings: GPU startup and repeated-session stability

The upstream LiteRT-LM issue tracker contains a reproducible Android GPU startup/rendering problem: [LiteRT-LM issue #4315](https://github.com/google-ai-edge/LiteRT-LM/issues/4315) reports that `Engine.initialize()` can stall rendered frames for roughly 0.57–0.58 seconds on Adreno devices even when initialization runs off the main thread. The report tested 0.18.0 and 0.19.0; it attributes the stall to GPU delegate setup/weight conversion. The issue remained open in the research snapshot. The v0.21.0 release notes list several GPU and stability changes but do not explicitly claim this rendering stall is fixed. Therefore, we must not assume that moving initialization to `Dispatchers.IO` alone guarantees a responsive UI.

JARVIS now includes a device-only instrumentation probe, `LiteRtGpuFrameStabilityTest`, adapted from the issue's `FrameMetrics` approach. It measures frame gaps during cold local-engine initialization and requires a verified model already present in app-private storage; CI/emulator runs without that large model skip the probe rather than downloading it. The physical-device run logs the actual backend and inference duration, and flags a frame gap above 50 ms. The issue author tested native advanced settings (`gpu_context_low_priority` and `convert_weights_on_gpu=false`) through custom C API additions. Those controls are not exposed by the published Kotlin API in the issue report, and the measurements show trade-offs: lower GPU priority lengthened load time, while CPU weight conversion substantially lengthened initialization. JARVIS will not copy an unsupported native patch or silently change the backend based on results from a different phone. We will keep the runtime pinned and make the Redmi's measured behavior the deciding evidence.

The same model card reports approximately 3.25–3.27 GiB peak CPU RSS on Pixel 8a and 3.41–3.46 GiB on Galaxy S26 for its stated prompt/cache benchmark. Those figures make CPU fallback a real memory-admission decision, not a free safety net. The model card confirms that the pinned INT8 artifact supports CPU and GPU paths, but does not establish compatibility or performance on Adreno 610.

The exact LiteRT-LM v0.21.0 Kotlin source also exposes a cancellation lifecycle hazard: the Flow adapter's awaitClose block is empty, while Conversation.cancelProcess() is a separate native API. Cancelling a coroutine collector alone therefore does not prove that native inference stopped. JARVIS now uses the callback API directly, requests cancelProcess() when its caller is cancelled, and waits for onDone/onError before closing the Conversation. If the terminal callback is not observed within 15 seconds, the provider retains the pending Conversation, marks the local path unavailable and refuses another inference or Engine.close() until completion is confirmed. Shutdown retries cancellation and waits before releasing the Engine. The physical-device LiteRtCancellationStabilityTest warms the engine, waits until the current stream has emitted its first model-content chunk while the native stream remains active, then cancels and verifies shutdown does not complete while the native operation is still reported active. It skips when the verified model is absent and never downloads it. Source: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Conversation.kt

Additional acceptance gates before device approval:
- Measure frame gaps during first GPU initialization and warm engine reload; target no app-visible stall above 50 ms, and record any system-wide GPU wait separately.
- Capture a Perfetto trace if frame gaps exceed the target; distinguish GPU delegate/weight-conversion stalls from main-thread work.
- Run at least 10 short warm turns while tracking PSS, available RAM, low-memory state, latency and backend; fail qualification if memory grows persistently or Android enters low-memory state.
- Repeat a 10–15 minute session and measure thermal/battery behavior before accepting the GPU path.
- If GPU startup is disruptive on the Redmi, evaluate a user-confirmed CPU mode or deferred local-engine activation against actual latency and memory measurements; do not ship an unverified workaround.

## Downloader test coverage gap

A loopback socket regression uses a local TCP server and a socket-backed connection to verify that cancellation closes an actual blocked socket read and that the preserved partial resumes to a hash-verified artifact. It validates socket close/recovery at the downloader boundary; it does not replace a live Hugging Face endpoint test or physical Redmi network qualification.

The downloader implements pinned-size/SHA-256 verification, checked HTTP Range resume, content-length validation, cancellation checks, and verified-file installation. The transport and artifact metadata are injectable so instrumentation tests can exercise the protocol with tiny local payloads instead of downloading the 1.63 GiB production model. The fake-connection suite covers fresh install, exact 206 resume, ignored Range/200 restart, malformed Content-Range, 416, truncated-transfer restart recovery, cancellation/resume, oversized response data, corrupted resume prefixes, final SHA-256 mismatch, a permitted documented CDN redirect, rejected unapproved/downgrade redirects, and the five-hop redirect limit. A follow-up hardening change registers each redirect and response connection with the download coroutine's cancellation lifecycle, disconnecting sockets on cancellation or exceptional completion instead of waiting for connect/read timeouts. Instrumentation regressions hold a fake connect and a fake response read open, then assert cancellation disconnects each before a 3-second guard expires. This closes the previously untested blocked-I/O cancellation path once exact-head instrumentation CI passes. Live endpoint timeout behavior, storage exhaustion, and process death at each write/rename boundary remain future hardening opportunities. The full model's pinned hash remains the final integrity gate.

## Device qualification still required

CI and emulator tests can validate compilation, routing policy, model metadata, safe model-absent behavior and runtime integration. They cannot prove the real Redmi's GPU delegate, inference latency, memory pressure, temperature, battery impact or HyperOS process stability.

The physical Redmi acceptance test must measure:
- available RAM before loading, peak process RSS and whether Android kills other apps
- GPU initialization on Adreno 610 and successful GPU inference
- CPU fallback after a deliberate GPU failure
- first-token latency, warm tokens/second and accuracy on a fixed local task suite
- thermal and battery impact across repeated 10–15 minute sessions
- operation with Wi-Fi and mobile data disabled in Offline-only mode
- download cancellation, corrupt-file rejection, restart recovery and integrity verification after process restart

A model that initializes but is too slow, thermally unstable or memory-hostile will not be marked device-accepted.

## Android phone-control privacy boundary

- Accessibility events are received, but JARVIS does not continuously traverse screen content from those events. Screen text is read only when the owner explicitly asks; password-field text and descriptions are excluded.
- Generic taps require an exact, unique visible label and are restricted to low-risk navigation controls. A fresh approval is shown before the tap. Text entry has its own approval overlay, revalidates the focused target, blocks password fields, and never presses Enter/Send/Submit. Consequential controls such as Pay, Delete, Send, Submit and Publish remain blocked from generic tapping.
- Opening an installed app or Android settings page requires a separate approval prompt. App selection uses exact launcher labels/package names; ambiguous matches never launch automatically.
- Notification events are ignored. When the owner explicitly asks to read notifications, JARVIS takes a one-time snapshot of currently active, non-secret notifications. It maintains no rolling notification-text cache and does not persist notification content.
- Gallery/file access is explicit: image/video metadata is indexed only on request, and a folder must be deliberately shared through Android's Storage Access Framework. The gallery index does not upload photos or videos.
- The APK-install permission is declared only for the existing explicit updater flow. `AppUpdater` is blocked in Offline-only and hands any downloaded APK to Android's system installer UI; JARVIS does not silently install it. No APK download or installation is performed as part of this PR.
 
## Dependency hardening

LiteRT-LM Android 0.21.0 is pinned. Guava Android is explicitly pinned to 33.8.0-android to override the runtime's older transitive dependency. This includes the CVE-2026-102554 deserialization-allocation fix and the later upstream hash-flooding hardening.

## Not included

This work does not bundle a separate offline speech model or always-on wake-word detector; Offline-only voice relies on the Android-provided on-device speech recognizer and an installed offline language pack. It also does not add autonomous background LLM execution, automatic model updates, GPU-only assumptions, or unrestricted local model tool-calling. Local inference may propose an action; only the native JARVIS approval and permission paths can execute it.
