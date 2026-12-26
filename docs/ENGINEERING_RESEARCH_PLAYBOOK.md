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

### JR-PYTHON-CHAQUOPY-005 — Python/Kotlin bridge, cancellation and threading

**Sources:**
- https://www.chaquo.com/chaquopy/doc/current/faq.html
- https://www.chaquo.com/chaquopy/doc/current/cross.html
- https://www.chaquo.com/chaquopy/doc/current/python.html

**Finding:** Chaquopy runs Python inside the Android app process by default, not in a separate process. Python calls must cooperate with cancellation; arbitrary running Python code cannot simply be assumed interruptible from Kotlin. CPython's GIL limits simultaneous Python-bytecode execution. Cross-language reference cycles can leak, and non-Java/non-Python-created threads that call Java APIs must detach before exit.

**JARVIS application:** Keep Python as a bounded local execution/orchestration runtime, not a security boundary or isolated sandbox. Define typed, size-limited Kotlin/Python contracts; keep permissions and device actions in Kotlin; propagate cancellation tokens and deadlines; avoid CPU-bound thread fan-out; break cross-language object cycles; and use a separate isolated process/guest for genuinely untrusted code.

**Regression obligations:** Cancellation at every long-running tool boundary, malformed/oversized bridge payloads, repeated calls and memory leak checks, thread ownership, app process death/restart, and proof that Python cannot bypass Kotlin permission/approval gates.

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

- Physical Redmi GPU initialization and frame pacing on Adreno 610.
- LiteRT-LM conversation cancellation and native resource cleanup under lifecycle changes.
- Model downloader redirect policy, timeouts, storage exhaustion and atomic-install crash recovery.
- Offline-only race tests across every network-owning subsystem.
- Python/Kotlin bridge cancellation, type contracts, resource quotas and process isolation.
- Cross-specialist handoff evidence, mission fencing, replay protection and rollback.
- Android background execution, battery optimization and HyperOS process lifecycle behavior.

## Change log

- 2026-12-26: Added upstream LiteRT-LM single-thread ownership/lifecycle guidance; applied serial native executor, failed-initialization close correction, and native cancelProcess/terminal-callback handling in the offline provider, with executor-confinement tests. Added task-scoped runtime research cards for LiteRT-LM, GitHub Actions concurrency, Android profiling, Chaquopy/Python bridge and Android process lifecycle, with relevance/trust tests. Added model-delivery and broader evidence cards to this playbook and the research-to-code protocol to JARVIS's core charter.
