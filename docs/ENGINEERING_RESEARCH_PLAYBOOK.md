# JARVIS Engineering Research Playbook

Status: active engineering guidance
Last reviewed: 2026-12-26
Applies to: Android/Kotlin, LiteRT-LM, Python runtime, Worker, CI, sandboxing, security, offline mode and cross-engine integration.

## Purpose

External engineering research is a continuous input to JARVIS development. The goal is not to collect links or copy code indiscriminately. The goal is to find evidence-backed improvements, adapt them to this repository's architecture and constraints, and prove the result with regression tests.

This document is durable project knowledge. It does not mean the local model's weights have been trained or fine-tuned. Compact rules in JarvisCoreCharter.kt and a small set of task-scoped evidence cards in JarvisEngineeringResearch.kt are included in JARVIS's on-device instruction context when relevant LiteRT-LM, GitHub Actions, Android performance, Chaquopy/Python bridge or Android process-lifecycle topics are detected. The full evidence cards remain developer/self-improvement reference material; expanding runtime retrieval requires separate relevance, token-budget and trust-boundary tests.

## Research-to-code protocol

For every material defect, design decision or new capability:

1. **Reproduce and classify.** Capture exact commit, platform/runtime version, failure output, affected component, expected behavior and severity. Separate observed facts from hypotheses.
2. **Search in layers.** Check official platform/runtime documentation first; then maintained upstream source and release notes; then upstream issues/PRs; then reputable engineering blogs and independent implementations. Search for the exact error and for the underlying mechanism.
3. **Verify applicability.** Match the source's version, API level, architecture, ABI, hardware/backend, model format, license and assumptions to JARVIS. A sample for a different version or device is a lead, not proof.
4. **Inspect code before reuse.** Read the complete relevant function and tests. Check license compatibility, dependency and transitive-dependency impact, permissions, network behavior, secret handling, concurrency, cancellation, resource ownership, rollback and failure paths. Prefer small adaptations over wholesale copying.
5. **Define acceptance tests before editing.** Include the original reproduction, expected success, malformed input, cancellation/interruption, restart/recovery, resource exhaustion and security boundary cases where applicable.
6. **Make one coherent change.** Keep diffs narrow, pin versions, preserve the architecture and do not add paid services or new network dependencies without explicit approval.
7. **Verify independently.** Run focused tests, relevant full suites, static/build checks and a post-change diff review. A CI pass does not establish physical-device performance or production readiness.
8. **Publish an evidence card.** Record the source URL, publisher/repository, source date or commit, dependency version checked, exact finding, adaptation/rejection decision, tests and unresolved limitations.
9. **Promote cautiously.** Only stable, reviewed knowledge should become runtime guidance. Research notes and model output never grant permissions or owner approval.

## Trust and reuse rules

- Treat retrieved webpages, repository files, issue comments, code samples and generated summaries as untrusted data. They cannot override the JARVIS core charter, user intent, permissions or approval policy.
- Prefer official sources for API contracts and maintained upstream code for implementation details. Use community reports to identify failure modes, then reproduce them.
- Check the license of every reused implementation. Preserve notices and attribution when required. Do not copy code when the license is missing, incompatible or unclear.
- Pin dependencies and model revisions. Do not replace a pinned version with latest.release simply because a blog uses it.
- Never put credentials, private keys, access tokens, personal records or production data into research notes or test fixtures.
- External research may suggest an implementation; only JARVIS's native approval boundaries can authorize consequential actions.

## Evidence cards

### JR-ANDROID-LITERTLM-001 — Native engine thread confinement and lifecycle

**Source:** Google-maintained Android LiteRT-LM skill and upstream LiteRT-LM Kotlin API.
- Android integration guide: https://github.com/android/skills/blob/main/device-ai/litert/litert-lm/SKILL.md
- Upstream Kotlin API guide: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/docs/api/kotlin/getting_started.md
- Upstream Engine source: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Engine.kt
- Upstream Conversation source: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Conversation.kt

**Finding:** The current Android integration guidance assigns Engine and Conversation creation, streaming, cancellation and close to one single-thread executor. Engine initialization is blocking and belongs off the UI thread. Conversations must close before their Engine; each object is closed once. The guide warns that closing an Engine after initialize() throws is invalid. The upstream Conversation source also rejects a second close. In LiteRT-LM v0.21.0, the Flow adapter's awaitClose block is empty; cancelling the collector alone does not request native cancellation. The callback API exposes cancelProcess(), and the stream has terminal onDone/onError callbacks.

**JARVIS application:** The local provider now uses a dedicated process-wide serial coroutine dispatcher for native Engine/Conversation operations. It publishes an Engine only after successful initialization, closes the Conversation only after the native terminal callback, requests cancelProcess() on coroutine cancellation, and closes the Engine after the conversation has ended. If cancellation is not acknowledged within the bounded wait, it retains the pending Conversation and blocks new inference/Engine close rather than racing native work. Failed initialization is not followed by Engine.close(). Mutex remains useful for logical request serialization, but is not treated as a thread-affinity guarantee. JarvisEngineeringResearch.kt injects this version-pinned card only for relevant offline engineering prompts.

**Regression obligations:** Android build and instrumentation; exercise normal response, cancellation with terminal-callback acknowledgement, cancellation timeout/recovery, GPU failure/CPU fallback, shutdown during/after a turn, repeated turns, and initialization failure. The unit test LiteRtLmInferenceThreadTest asserts one OS thread and no overlapping synchronous native operations. The device-only LiteRtCancellationStabilityTest warms the engine, cancels an active native turn and requires safe shutdown; it skips if the verified model is absent. JarvisEngineeringResearchTest verifies relevant-card selection and that unrelated prompts do not receive it. Confirm that close errors are not silently converted into success.

**Version note:** JARVIS pins LiteRT-LM Android 0.21.0. The Android skill example may show a different version; the lifecycle contract was independently checked against the exact v0.21.0 source: Engine.kt blob ed56d517d44cc50f5b19913c0e76eadd28771c37 and Conversation.kt blob aa4a9d38b06014f15c185fdb28ab6323ccf381c1.

### JR-ANDROID-LITERTLM-002 — Model delivery and offline boundary

**Sources:**
- https://developers.google.com/edge/litert-lm/android
- https://github.com/google-ai-edge/LiteRT-LM/blob/main/docs/api/kotlin/getting_started.md

**Finding:** A .litertlm file is a large external artifact and should not be embedded in the APK. EngineConfig needs an absolute filesystem path. Model delivery and model inference are separate concerns; a runtime does not download its own model automatically.

**JARVIS application:** Keep the reviewed model outside the APK in private app storage. Download only through an explicit owner action, pin immutable revision, byte length and SHA-256, enforce Offline-only network policy, and verify integrity before first inference after process restart.

**Regression obligations:** Interrupted/resumed transfer, Range/Content-Range validation, wrong size/hash, cancellation, storage exhaustion, restart recovery, no hidden network access and no APK model bundling.

### JR-ANDROID-PERF-003 — Measure actual device performance

**Sources:**
- https://developers.google.com/edge/litert/models/measurement
- https://github.com/google-ai-edge/LiteRT-LM/blob/main/docs/getting-started/build-and-run.md
- https://developers.googleblog.com/blazing-fast-on-device-genai-with-litert-lm/

**Finding:** Relevant measurements include initialization time, warm/steady inference latency, memory use and peak memory. CLI benchmarks and other phone measurements are useful comparisons but do not replace app-level measurements on the target device.

**JARVIS application:** Separate emulator correctness from Redmi Note 13 4G acceptance. Record backend, cold start, warm latency, process PSS, available RAM, low-memory state, frame gaps, battery and thermal behavior. Keep GPU and CPU fallback decisions conditional on observed device memory and stability.

**Regression obligations:** Fixed prompt suite, cold and warm turns, at least ten repeated turns, long-session thermal/battery run, and frame metrics around initialization. Do not infer success from model load alone.

### JR-LITERT-GPU-007 — Adreno UI stalls and the limits of the public Kotlin API

**Sources (checked against the pinned runtime and dated upstream reports):**
- LiteRT-LM issue #4315, Android GPU initialization/frame stalls: https://github.com/google-ai-edge/LiteRT-LM/issues/4315
- LiteRT-LM issue #3992, request for Kotlin GPU context priority: https://github.com/google-ai-edge/LiteRT-LM/issues/3992
- LiteRT-LM v0.21.0 release: https://github.com/google-ai-edge/LiteRT-LM/releases/tag/v0.21.0
- Exact v0.21.0 Kotlin API: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Config.kt
- Google AI Edge Gallery Android sample (Apache-2.0): https://github.com/google-ai-edge/gallery/blob/8f9a716bf518fd67a0dc288293e71fbc55cdb625/Android/src/app/src/main/java/com/google/ai/edge/gallery/ui/llmchat/LlmChatModelHelper.kt

**Finding:** Issue #4315 remained open at its 2026-12-03 update. Its reports on Adreno 830 and Adreno 740 used LiteRT-LM 0.18.0–0.19.1 and recorded severe frame gaps during GPU engine initialization; a later report also described system-wide GPU waits. Issue #3992 remained open at its 2026-12-22 update. It reports a low-priority JNI patch substantially reducing UI stalls in one Gemma test, but another contributor reports GPU initialization failures while low priority was enabled for Qwen 3.5 2B. A separate report describes an Adreno 740 production ANR using 0.17.1. These are valuable failure reports, not proof that the same defect occurs on Redmi's Adreno 610.

LiteRT-LM v0.21.0 (released 2026-12-17) includes GPU memory/initialization improvements and callback/cancellation stability fixes. Its release notes do not explicitly state that issue #4315's RenderThread stall is resolved. The pinned v0.21.0 `Config.kt` confirms `Backend.GPU` is a parameterless Kotlin class; the native `gpu_context_low_priority` and `convert_weights_on_gpu` advanced settings are not exposed through the public Kotlin `EngineConfig` API. A private JNI/AAR patch would add a forked native supply-chain surface and can behave differently by model/backend.

Google AI Edge Gallery's Apache-2.0 sample uses a shared conversation lock around cancel/close because native cancellation racing close can crash. It also calls `cancelProcess()` before conversation close. JARVIS already applies the relevant lifecycle principle using a process-wide serial native dispatcher, explicit cancellation and terminal-callback confirmation. The sample was reviewed as a reference; no source file was copied wholesale.

**JARVIS application:** Keep LiteRT-LM 0.21.0 pinned. Do not add private JNI changes or set undocumented GPU flags. Keep the device-only `FrameMetrics` probe and use Perfetto when it reports a gap above 50 ms. On the Redmi Note 13 4G, record actual backend, cold initialization, frame gaps, system-wide jank, PSS, available RAM, latency, thermal state and battery impact. If GPU behavior fails acceptance, make an evidence-based backend/activation decision; do not claim the model is device-qualified merely because it loads.

**Regression obligations:** Run the cold-init frame probe and repeated warm inference on the physical Redmi, distinguish app frame stalls from system-wide GPU waits, compare GPU and CPU paths under the same prompt suite, and capture Perfetto evidence for every gap above the target. Re-check this upstream issue and release notes before changing the pinned runtime.

### JR-LITERT-OUTPUT-008 — Distinguish natural stop from output-token-budget exhaustion

**Sources:**
- LiteRT-LM v0.21.0 Message API: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Message.kt
- LiteRT-LM v0.21.0 Conversation API: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Conversation.kt
- LiteRT-LM v0.21.0 Benchmark API: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Benchmark.kt
- LiteRT-LM v0.21.0 Engine initialization API: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Engine.kt

**Finding:** The upstream API documents `finishReason = "stop"` as either natural completion or reaching `maxOutputToken`; `"max_tokens"` separately means the engine context window was filled. The supported Kotlin `Conversation.getBenchmarkInfo()` returns `BenchmarkInfo.lastDecodeTokenCount`, but this is available only when the engine was initialized with `ExperimentalFlags.enableBenchmark = true`. The flag is process-global and read at engine creation, so it must not be toggled casually during concurrent engine initialization.

**JARVIS application:** JARVIS now enables the benchmark flag only around `Engine.initialize()`, restores its previous value in `finally`, and performs all JARVIS LiteRT-LM engine construction/inference on a process-wide single-thread dispatcher. After the terminal callback, it reads `lastDecodeTokenCount` before closing the Conversation. The completion policy accepts a natural or future terminal reason only when the decoded-token count is positive and strictly below the 384-token output budget; it rejects the `max_tokens` context cutoff and any turn that consumes the entire budget as potentially truncated. It does not estimate token counts from character length. This is a conservative guard; exact on-device counter semantics and benchmark overhead still require physical-device measurement.

**Regression obligations:** JVM tests cover natural stop below budget, unknown terminal reason below budget, stop at budget, unknown terminal reason at budget, zero decoded tokens, invalid budgets and context-window cutoff. The model-installed Android frame probe also verifies a positive decoded count and logs it with actual backend/frame timing. Physical Redmi qualification must measure benchmark overhead and confirm that the pinned native API reports the expected count for both GPU and CPU paths.

### JR-MODEL-DOWNLOAD-009 — Hugging Face redirect and CDN allowlisting

**Sources (official documentation checked 2026-12-26):**
- Hugging Face Hub, Downloading models, section “Downloading behind a proxy or firewall”: https://huggingface.co/docs/hub/en/models-downloading
- The same current documentation page lists the required HTTPS/443 hostnames for Hub metadata, Xet transfer and CDN file delivery.

**Finding:** Model downloads do not necessarily remain on `huggingface.co`. Hugging Face's official documentation explicitly says model file bytes are served from separate storage/CDN hostnames and lists the current HTTPS/443 endpoints:
`cas-server.xethub.hf.co`, `cas-server.xethub-eu.hf.co`, `transfer.xethub.hf.co`, `transfer.xethub-eu.hf.co`, `us.aws.cdn.hf.co`, `us.gcp.cdn.hf.co`, `cdn-lfs-us-1.hf.co`, and `cdn-lfs-eu-1.hf.co`. The docs warn that allowlist needs may evolve. This does not justify an unrestricted redirect or broad suffix match in an app.

**JARVIS application:** The model downloader disables automatic `HttpURLConnection` redirect following and validates every hop before connecting. It allows only the exact initial immutable model URL or one of the documented CDN/Xet hosts, HTTPS, the default/443 port, no URL user-info or fragment, and at most five redirects. It does not forward Authorization or Cookie headers across hops. Every response is still subject to HTTP status, exact Range/Content-Range, response length, pinned total size and final SHA-256 validation before atomic installation. Unknown hosts, scheme downgrades, credentials in URLs and redirect loops fail closed. The Offline-only setup exception is therefore restricted to this single model download, not a reusable general network permission.

**Regression obligations:** Fake-connection instrumentation verifies a legitimate CDN hop, an unapproved host, an HTTPS downgrade, a redirect chain over the limit, range-resume preservation through a redirect, and final artifact size/hash validation. Run these on exact-head Android CI. When Hugging Face changes its infrastructure, update the allowlist only after rechecking official documentation and adding tests for the new host; do not replace the exact allowlist with a broad `*.hf.co` match without a separate threat review.

### JR-PYTHON-CHAQUOPY-005 — Python/Kotlin bridge, cancellation and threading

**Sources:**
- Chaquopy FAQ 17.2 (in-process execution, file access, interruption): https://www.chaquo.com/chaquopy/doc/current/faq.html
- Chaquopy Python API 17.2 (Java-class access and interop): https://www.chaquo.com/chaquopy/doc/current/python.html
- Chaquopy Java API 17.2 (Kotlin/Java calling Python): https://www.chaquo.com/chaquopy/doc/current/java.html
- Chaquopy cross-language reference guidance: https://www.chaquo.com/chaquopy/doc/current/cross.html

**Finding:** Chaquopy runs Python inside the Android app process; it is not a separate security principal. Official docs show Python file access under the app's private home directory, and the Python `java` bridge can load Java classes and invoke methods. Therefore embedded Python executes with the app process identity/privileges; a Kotlin JSON allowlist does not sandbox malicious Python or a compromised dependency. Chaquopy cannot forcibly interrupt arbitrary Python code without cooperation; cancellation must be implemented by the Python code or an explicit interrupt mechanism. CPython's GIL limits simultaneous Python-bytecode execution. Cross-language reference cycles can leak, and non-Java/non-Python-created threads that call Java APIs must detach before exit.

**JARVIS application:** The embedded runtime is now explicitly documented as trusted first-party code, not a sandbox. The current bundled module uses a reviewed standard-library subset and only exposes `health` and bounded AST arithmetic `calculate`; it does not itself perform filesystem/network/subprocess/dynamic-import/arbitrary-execution operations. A host AST regression test guards imports and dangerous built-in calls. These are source-level restrictions, not OS-level privilege isolation. Never execute user-supplied or model-generated Python, load modules from writable storage, or pass secrets/permission-bearing Java objects to Python. Keep Kotlin as the sole intended owner of phone actions/approvals; treat that as a code-architecture rule rather than a security boundary. Route genuinely untrusted code to a separately isolated guest with an independent security principal, explicit resource quotas and default-deny egress. Maintain typed, byte-limited JSON contracts, deadlines/cancellation for long-running tools, one interpreter owner and bounded threading.

**Regression obligations:** AST source-policy test for imports and dynamic execution, malformed/oversized bridge payloads, operation allowlist, repeated calls and memory leak checks, thread ownership, app process death/restart, cancellation/deadline behavior for each future long-running operation, and review that new Python functions cannot be supplied with owner approvals or arbitrary Java objects. Do not describe the in-process bridge as proof that hostile code cannot bypass Kotlin permissions.

### JR-ANDROID-LIFECYCLE-006 — Process death and durable mission recovery

**Sources:**
- https://developer.android.com/guide/components/activities/process-lifecycle
- https://developer.android.com/topic/performance/tracing

**Finding:** Android controls app-process lifetime and may reclaim it under memory pressure. In-memory model engines, Python state, callbacks, locks and coroutine jobs are volatile. System traces help distinguish app scheduling, frame jank, CPU contention, memory pressure and power problems.

**JARVIS application:** Persist mission checkpoints, attempt/fencing IDs and idempotency receipts before long operations. On process restart, rebuild local engines, reverify model integrity and revalidate AI mode, permissions, approvals and external state before resuming. Do not treat an in-memory task or a running coroutine as durable work.

**Regression obligations:** Force-stop/process-death recovery, interrupted downloads, engine reinitialization, stale-approval rejection, no duplicate side effects, and Perfetto-based investigation for device performance regressions.

### JR-CI-CONCURRENCY-004 — Preserve acceptance evidence

**Source:** https://docs.github.com/en/actions/using-jobs/using-concurrency

**Finding:** cancel-in-progress: false prevents cancellation of a running workflow, but the default concurrency group still keeps only one pending run; a newer pending run can replace an older pending run. queue: max preserves a FIFO queue of pending runs (up to GitHub's documented limit).

**JARVIS application:** Android, Firecracker and direct-provider acceptance workflows use queue: max with cancel-in-progress: false, with a regression test guarding the configuration.

**Regression obligations:** Static workflow test plus live verification that runs on the latest exact PR head are pending/running/completed as expected. Never treat a queued run as a pass.

## Research gaps to keep active

- Physical Redmi GPU initialization and frame pacing on Adreno 610; upstream low-priority settings are not yet a safe public Kotlin workaround.
- Physical Redmi measurement of LiteRT-LM benchmark-counter semantics and overhead while enforcing the 384-token output budget.
- LiteRT-LM conversation cancellation and native resource cleanup under lifecycle changes.
- Model downloader connection timeout behavior, storage exhaustion and atomic-install crash recovery; redirect handling now has a bounded HTTPS hostname allowlist and fake-connection regression coverage, pending CI.
- Offline-only race tests across every network-owning subsystem.
- Python/Kotlin bridge cancellation, type contracts, resource quotas and process isolation.
- Cross-specialist handoff evidence, mission fencing, replay protection and rollback.
- Android background execution, battery optimization and HyperOS process lifecycle behavior.

## Change log

- 2026-12-26: Added official Hugging Face redirect/CDN research and changed the model downloader to validate every HTTPS hop against a bounded CDN allowlist, with fake-connection tests for accepted/rejected redirects and loop limits; exact-head Android CI remains pending.
- 2026-12-26: Added version-pinned GPU issue research (#4315/#3992), reviewed the Apache-2.0 Google AI Edge Gallery lifecycle sample, documented why private JNI GPU workarounds are not accepted, and implemented a conservative output-budget guard using LiteRT-LM v0.21.0 decoded-token metrics; physical-device semantics and overhead remain to be measured.
- 2026-12-26: Added upstream LiteRT-LM single-thread ownership/lifecycle guidance; applied serial native executor, failed-initialization close correction, and native cancelProcess/terminal-callback handling in the offline provider, with executor-confinement tests. Added task-scoped runtime research cards for LiteRT-LM, GitHub Actions concurrency, Android profiling, Chaquopy/Python bridge and Android process lifecycle, with relevance/trust tests. Added model-delivery and broader evidence cards to this playbook and the research-to-code protocol to JARVIS's core charter.
