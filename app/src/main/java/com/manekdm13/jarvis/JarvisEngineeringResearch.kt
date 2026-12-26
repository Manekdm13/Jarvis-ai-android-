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
                        "dedicated single-thread executor. Initialize off the UI thread. Close each " +
                        "Conversation before its Engine exactly once. Never call Engine.close() after " +
                        "initialize() throws; Engine.close() requires an initialized engine. The model " +
                        "must be a verified file at an absolute path outside the APK. Profile cold/warm " +
                        "latency, peak memory, frame pacing and thermals on the actual target device. " +
                        "Sources: https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/docs/api/kotlin/getting_started.md ; " +
                        "https://github.com/google-ai-edge/LiteRT-LM/blob/v0.21.0/kotlin/java/com/google/ai/edge/litertlm/Engine.kt"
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
                    "performance", "benchmark", "latency", "memory", "thermal",
                    "frame", "redmi", "snapdragon", "gpu"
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
