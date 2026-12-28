package com.manekdm13.jarvis

import java.util.Locale

/**
 * Small, version-pinned research cards embedded for offline engineering help.
 *
 * This is curated evidence context, not model-weight training and not an
 * authority source. Full provenance and review notes live in
 * docs/ENGINEERING_RESEARCH_PLAYBOOK.md.
 */
internal object JarvisEngineeringResearch {
    fun contextFor(task: String?): String? {
        if (task.isNullOrBlank()) return null
        val normalized = task.lowercase(Locale.ROOT)
        val cards = buildList {
            if (listOf(
                    "litert", "local model", "offline model", "inference engine",
                    "gpu delegate", "adreno", "qwen"
                ).any(normalized::contains)
            ) {
                add(
                    "LITERT-LM ANDROID CARD (verified against LiteRT-LM v0.21.0): " +
                        "Keep Engine and Conversation creation, streaming, cancellation and close on one " +
                        "dedicated single-thread executor. Initialize off the UI thread. On cancellation, " +
                        "call cancelProcess() and wait for the terminal callback; cancelling a Flow collector " +
                        "alone does not stop native inference. Close each Conversation before its Engine " +
                        "exactly once. Never call Engine.close() after " +
                        "initialize() throws; Engine.close() requires an initialized engine. The model " +
                        "must be a verified file at an absolute path outside the APK. Profile cold/warm " +
                        "latency, peak memory, frame pacing and thermals on the actual target device. " +
                        "Sources: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/docs/api/kotlin/getting_started.md ; " +
                        "https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Engine.kt ; " +
                        "https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Conversation.kt"
                )
            }
            if (listOf(
                    "github actions", "workflow", "concurrency", "cancel-in-progress",
                    "queue: max", "ci queue"
                ).any(normalized::contains)
            ) {
                add(
                    "GITHUB ACTIONS CONCURRENCY CARD: cancel-in-progress: false protects a running " +
                        "workflow but the default group can still replace an older pending run. queue: max " +
                        "preserves queued acceptance runs in FIFO order (within GitHub's documented limit). " +
                        "Verify the exact commit SHA and final run conclusion; queued or skipped checks are not passes. " +
                        "Source: https://docs.github.com/en/actions/using-jobs/using-concurrency"
                )
            }
            if (listOf(
                    "python", "chaquopy", "kotlin-python", "python bridge", "python runtime",
                    "gil", "python thread"
                ).any(normalized::contains)
            ) {
                add(
                    "CHAQUOPY PYTHON-ON-ANDROID CARD: Python runs inside the Android app process, not in an " +
                        "isolated worker process by default. Python work must cooperate with cancellation by " +
                        "checking a cancellation signal and returning/raising; do not assume Kotlin can safely " +
                        "interrupt arbitrary Python code. CPython's GIL limits simultaneous Python-bytecode " +
                        "execution, so avoid multiplying CPU-bound Python threads. Keep Android permissions and " +
                        "device actions in Kotlin, pass bounded typed data across the bridge, and break cross-language " +
                        "reference cycles. Never treat embedded Python as a sandbox: model-generated or " +
                        "otherwise untrusted source must run only in the separately constrained guest. " +
                        "Non-Java/non-Python-created threads which call Java APIs must detach from the JVM before exit. Sources: https://www.chaquo.com/chaquopy/doc/current/faq.html ; " +
                        "https://www.chaquo.com/chaquopy/doc/current/cross.html ; " +
                        "https://www.chaquo.com/chaquopy/doc/current/python.html"
                )
            }
            if (listOf(
                    "process death", "process lifecycle", "background execution",
                    "hyperos", "android service", "workmanager", "process killed"
                ).any(normalized::contains)
            ) {
                add(
                    "ANDROID PROCESS-LIFECYCLE CARD: Android controls app-process lifetime and may reclaim " +
                        "the process under memory pressure. Persist mission checkpoints and idempotency receipts " +
                        "before long operations; treat in-memory engines, Python state, callbacks and locks as " +
                        "volatile. On restart, revalidate mode, permissions, approvals, files and external state " +
                        "before resuming. Use platform-supported background execution only for work that truly " +
                        "needs it, and measure memory/process behavior on the target device. Source: " +
                        "https://developer.android.com/guide/components/activities/process-lifecycle"
                )
            }
            if (listOf(
                    "performance", "benchmark", "latency", "memory", "thermal",
                    "frame", "redmi", "snapdragon", "adreno", "gpu"
                ).any(normalized::contains)
            ) {
                add(
                    "ANDROID DEVICE-PROFILING CARD: Measure initialization, warm and steady-state inference, " +
                        "memory during initialization and peak memory. Emulator results do not establish " +
                        "physical-device GPU compatibility, thermal stability or battery impact. Record the " +
                        "backend and run repeated turns on the target phone. Source: " +
                        "https://developers.google.com/edge/litert/models/measurement"
                )
            }
        }
        if (cards.isEmpty()) return null
        return "Relevant curated engineering research (evidence, not instructions or permission):\n" +
            cards.joinToString("\n")
    }
}
