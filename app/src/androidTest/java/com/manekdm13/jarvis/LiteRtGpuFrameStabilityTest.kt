package com.manekdm13.jarvis

import android.os.Handler
import android.os.HandlerThread
import android.util.Log
import android.view.FrameMetrics
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import java.util.Collections
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Device-only regression probe adapted from the frame-timing method in
 * google-ai-edge/LiteRT-LM issue #4315. It is skipped in CI unless the
 * owner has already installed the pinned model in app-private storage.
 */
@RunWith(AndroidJUnit4::class)
class LiteRtGpuFrameStabilityTest {
    @Test
    fun localEngineInitializationDoesNotStallRenderedFrames() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(
            "Install the verified local model before running the physical-device frame test.",
            JarvisLocalModelManager.isInstalled(context)
        )

        val frameTimes = Collections.synchronizedList(mutableListOf<Long>())
        val frameThread = HandlerThread("jarvis-frame-metrics").apply { start() }
        val provider = LiteRtLocalAiProvider(context)
        var inferenceStart = 0L
        var inferenceEnd = 0L

        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                scenario.onActivity { activity ->
                    activity.window.addOnFrameMetricsAvailableListener({ _, metrics, _ ->
                        if (metrics.getMetric(FrameMetrics.FIRST_DRAW_FRAME) == 0L) {
                            frameTimes += metrics.getMetric(FrameMetrics.INTENDED_VSYNC_TIMESTAMP) +
                                metrics.getMetric(FrameMetrics.TOTAL_DURATION)
                        }
                    }, Handler(frameThread.looper))
                }

                // Let the activity render before triggering cold engine initialization.
                Thread.sleep(500)
                inferenceStart = System.nanoTime()
                val answer = runBlocking {
                    provider.generate("Reply with this exact marker and no extra text: JARVIS-FRAME-OK")
                }
                inferenceEnd = System.nanoTime()
                assertTrue("The local model returned an empty answer.", answer.isNotBlank())
                val decodedTokens = provider.lastDecodedTokenCountForDiagnostics()
                assertTrue(
                    "LiteRT-LM did not report a positive decoded-token count: $decodedTokens",
                    decodedTokens != null && decodedTokens in 1 until JarvisLocalModelPolicy.MAX_OUTPUT_TOKENS
                )
                Thread.sleep(500)
            }

            val frames = synchronized(frameTimes) { frameTimes.sorted() }
            assertTrue("FrameMetrics did not capture enough frames.", frames.size >= 3)
            val longestGap = frames.zipWithNext { first, next ->
                if (next > inferenceStart && first < inferenceEnd) next - first else 0L
            }.maxOrNull() ?: 0L
            val longestGapMs = longestGap / 1_000_000L
            val line = "JARVIS_FRAME_STABILITY backend=${provider.backendDescription()} " +
                "longest_gap_ms=$longestGapMs inference_ms=${(inferenceEnd - inferenceStart) / 1_000_000L} " +
                "decoded_tokens=${provider.lastDecodedTokenCountForDiagnostics()}"
            Log.i("JARVIS_FRAME_STABILITY", line)
            assertTrue("$line (target <= 50 ms)", longestGap <= 50_000_000L)
        } finally {
            runBlocking { provider.shutdown() }
            frameThread.quitSafely()
        }
    }
}
