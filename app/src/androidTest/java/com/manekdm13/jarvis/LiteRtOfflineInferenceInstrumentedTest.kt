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
 * It intentionally skips on clean CI/emulators where the private model has not
 * been downloaded. Run it on the Redmi Note 13 4G after installing and verifying
 * the Qwen3 model from JARVIS Settings.
 */
@RunWith(AndroidJUnit4::class)
class LiteRtOfflineInferenceInstrumentedTest {
    @Test
    fun verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(
            "Install and verify Qwen3 0.6B in JARVIS Settings before this device test.",
            JarvisLocalModelManager.verifyInstalled(context)
        )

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

                val memoryInfo = Debug.MemoryInfo()
                Debug.getMemoryInfo(memoryInfo)
                Log.i(
                    TAG,
                    "turn=${index + 1}, elapsedMs=${elapsedMs}, " +
                        "totalPssKb=${memoryInfo.totalPss}, answerChars=${answer.length}"
                )
            }
        } finally {
            LiteRtLocalAiProvider.unload()
        }

        // A fresh provider call after unload verifies that native resources can be
        // recreated rather than leaving the runtime in a stale/closed state.
        val afterUnload = provider.generate("Reply with the word ready.")
        assertTrue("Runtime did not recover after unload.", afterUnload.isNotBlank())
        LiteRtLocalAiProvider.unload()
    }

    private companion object {
        const val TAG = "JARVIS_OFFLINE_ACCEPTANCE"
    }
}
