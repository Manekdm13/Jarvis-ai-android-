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
 * Device acceptance test for the real LiteRT native runtime.
 *
 * It skips on clean CI/emulators where the private model has not been downloaded.
 * Set the instrumentation argument jarvis.requireOfflineModel=true on a physical
 * acceptance run so a missing model fails instead of being reported as a skip.
 */
@RunWith(AndroidJUnit4::class)
class LiteRtOfflineInferenceInstrumentedTest {
    @Test
    fun verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded() = runBlocking {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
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

        val provider = LiteRtLocalAiProvider(
            context,
            "You are JARVIS. Answer accurately and concisely."
        )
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

                val memoryInfo = Debug.MemoryInfo()
                Debug.getMemoryInfo(memoryInfo)
                Log.i(
                    TAG,
                    "turn=${index + 1}, elapsedMs=${elapsedMs}, " +
                        "totalPssKb=${memoryInfo.totalPss}, answerChars=${answer.length}"
                )
            }

            // Unload and regenerate through the same provider to verify that native
            // resources can be recreated rather than leaving a stale engine reference.
            LiteRtLocalAiProvider.unload()
            val afterUnload = provider.generate("Reply with the word ready.")
            assertTrue("Runtime did not recover after unload.", afterUnload.isNotBlank())
        } finally {
            LiteRtLocalAiProvider.unload()
        }
    }

    private companion object {
        const val TAG = "JARVIS_OFFLINE_ACCEPTANCE"
    }
}
