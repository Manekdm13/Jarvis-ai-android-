package com.manekdm13.jarvis

import android.os.Debug
import android.util.Log
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Device acceptance tests for the real LiteRT native runtime.
 *
 * These tests skip on clean CI/emulators where the private model has not been downloaded.
 * Set jarvis.requireOfflineModel=true so missing/corrupt model state fails acceptance.
 */
@RunWith(AndroidJUnit4::class)
class LiteRtOfflineInferenceInstrumentedTest {
    @Test
    fun verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        requireVerifiedModel(context)

        val provider = newProvider(context)
        val prompts = listOf(
            "Reply with a short greeting.",
            "What is 17 multiplied by 19? Show the result.",
            "In one sentence, explain why food safety matters."
        )

        try {
            prompts.forEachIndexed { index, prompt ->
                val startedAt = System.nanoTime()
                val answer = provider.generate(prompt)
                val elapsedMs = (System.nanoTime() - startedAt) / 1_000_000L

                assertTrue("Offline turn ${index + 1} returned an empty answer.", answer.isNotBlank())
                if (index == 1) {
                    assertTrue(
                        "The offline arithmetic response did not contain the correct result (323): $answer",
                        Regex("\\b323\\b").containsMatchIn(answer)
                    )
                }
                logRuntimeMetrics("turn=${index + 1}", elapsedMs, answer)
            }

            LiteRtLocalAiProvider.unload()
            val afterUnload = provider.generate("Reply with the word ready.")
            assertTrue("Runtime did not recover after unload.", afterUnload.isNotBlank())
        } finally {
            LiteRtLocalAiProvider.unload()
        }
    }

    @Test
    fun repeatedEngineUnloadReloadCyclesRemainUsable() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        requireVerifiedModel(context)
        val provider = newProvider(context)

        try {
            repeat(RELOAD_CYCLES) { cycle ->
                val firstStartedAt = System.nanoTime()
                val firstAnswer = provider.generate("For offline reload cycle ${cycle + 1}, reply briefly.")
                val firstElapsedMs = (System.nanoTime() - firstStartedAt) / 1_000_000L
                assertTrue("Inference failed before unload in cycle ${cycle + 1}.", firstAnswer.isNotBlank())
                logRuntimeMetrics("reloadCycle=${cycle + 1}, phase=loaded", firstElapsedMs, firstAnswer)

                LiteRtLocalAiProvider.unload()

                val reloadStartedAt = System.nanoTime()
                val reloadedAnswer = provider.generate("What is 17 multiplied by 19? Reply with the result.")
                val reloadElapsedMs = (System.nanoTime() - reloadStartedAt) / 1_000_000L
                assertTrue("Inference failed after reload in cycle ${cycle + 1}.", reloadedAnswer.isNotBlank())
                assertTrue(
                    "Reloaded runtime returned an incorrect arithmetic result in cycle ${cycle + 1}: $reloadedAnswer",
                    Regex("\\b323\\b").containsMatchIn(reloadedAnswer)
                )
                logRuntimeMetrics("reloadCycle=${cycle + 1}, phase=reloaded", reloadElapsedMs, reloadedAnswer)

                LiteRtLocalAiProvider.unload()
            }
        } finally {
            LiteRtLocalAiProvider.unload()
        }
    }

    @Test
    fun sustainedOfflineInferenceRemainsResponsiveAcrossTenTurns(): Unit = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        requireVerifiedModel(context)
        val provider = newProvider(context)
        var peakPssKb = 0
        logMemorySnapshot("beforeFirstInference")

        val prompts = listOf(
            "Give one practical benefit of offline AI.",
            "What is 17 multiplied by 19? Reply with the number.",
            "Name one basic food hygiene practice.",
            "Explain what a checksum verifies in one sentence.",
            "Give one example of a renewable energy source.",
            "What is 144 divided by 12? Reply with the number.",
            "Explain why clean water matters in food preparation.",
            "Name one way to reduce household food waste.",
            "What is 25 multiplied by 4? Reply with the number.",
            "Summarize the importance of food safety in one sentence."
        )

        try {
            prompts.forEachIndexed { index, prompt ->
                if (index == 5) {
                    // Explicitly release native allocations midway, then ensure
                    // the same provider can initialize and continue inference.
                    LiteRtLocalAiProvider.unload()
                    logMemorySnapshot("afterMidpointUnload")
                }

                val startedAt = System.nanoTime()
                val answer = provider.generate(prompt)
                val elapsedMs = (System.nanoTime() - startedAt) / 1_000_000L
                assertTrue("Sustained offline turn ${index + 1} returned an empty answer.", answer.isNotBlank())

                if (index == 1) {
                    assertTrue("Turn 2 arithmetic result was incorrect: $answer", Regex("\\b323\\b").containsMatchIn(answer))
                }
                if (index == 5) {
                    assertTrue("Turn 6 arithmetic result was incorrect after runtime reload: $answer", Regex("\\b12\\b").containsMatchIn(answer))
                }
                if (index == 8) {
                    assertTrue("Turn 9 arithmetic result was incorrect: $answer", Regex("\\b100\\b").containsMatchIn(answer))
                }

                val memoryInfo = Debug.MemoryInfo()
                Debug.getMemoryInfo(memoryInfo)
                peakPssKb = maxOf(peakPssKb, memoryInfo.totalPss)
                Log.i(
                    TAG,
                    "soakTurn=${index + 1}, elapsedMs=$elapsedMs, ${memorySnapshotFields(memoryInfo)}, peakPssKb=$peakPssKb, answerChars=${answer.length}"
                )
                if (index == 0) logMemorySnapshot("afterFirstInference")
            }
            Log.i(TAG, "soakComplete turns=${prompts.size}, peakPssKb=$peakPssKb")
            // JUnit 4 test methods must compile to JVM void-returning methods.
            Unit
        } finally {
            LiteRtLocalAiProvider.unload()
            logMemorySnapshot("afterFinalUnload")
        }
    }

    private fun logMemorySnapshot(phase: String) {
        val memoryInfo = Debug.MemoryInfo()
        Debug.getMemoryInfo(memoryInfo)
        Log.i(TAG, "memoryPhase=$phase, ${memorySnapshotFields(memoryInfo)}")
    }

    private fun memorySnapshotFields(memoryInfo: Debug.MemoryInfo): String {
        val runtime = Runtime.getRuntime()
        val javaHeapUsedKb = (runtime.totalMemory() - runtime.freeMemory()) / 1024L
        val javaHeapCommittedKb = runtime.totalMemory() / 1024L
        val javaHeapMaxKb = runtime.maxMemory() / 1024L
        val nativeHeapAllocatedKb = Debug.getNativeHeapAllocatedSize() / 1024L
        return "totalPssKb=${memoryInfo.totalPss}, " +
            "dalvikPssKb=${memoryInfo.dalvikPss}, " +
            "nativePssKb=${memoryInfo.nativePss}, " +
            "otherPssKb=${memoryInfo.otherPss}, " +
            "nativeHeapAllocatedKb=$nativeHeapAllocatedKb, " +
            "javaHeapUsedKb=$javaHeapUsedKb, " +
            "javaHeapCommittedKb=$javaHeapCommittedKb, " +
            "javaHeapMaxKb=$javaHeapMaxKb"
    }

    private suspend fun requireVerifiedModel(context: android.content.Context) {
        val modelInstalled = JarvisLocalModelManager.verifyInstalled(context)
        val requireModel = InstrumentationRegistry.getArguments()
            .getString("jarvis.requireOfflineModel")
            ?.toBooleanStrictOrNull() == true

        if (requireModel) {
            assertTrue(
                "Required Qwen3 0.6B model is missing or failed SHA-256 verification.",
                modelInstalled
            )
        } else {
            assumeTrue(
                "Install and verify Qwen3 0.6B in JARVIS Settings before this device test.",
                modelInstalled
            )
        }
    }

    private fun newProvider(context: android.content.Context) = LiteRtLocalAiProvider(
        context,
        "You are JARVIS. Answer accurately and concisely."
    )

    private fun logRuntimeMetrics(label: String, elapsedMs: Long, answer: String) {
        val memoryInfo = Debug.MemoryInfo()
        Debug.getMemoryInfo(memoryInfo)
        Log.i(
            TAG,
            "$label, elapsedMs=$elapsedMs, ${memorySnapshotFields(memoryInfo)}, " +
                "answerChars=${answer.length}"
        )
    }

    private companion object {
        const val TAG = "JARVIS_OFFLINE_ACCEPTANCE"
        const val RELOAD_CYCLES = 3
    }
}
