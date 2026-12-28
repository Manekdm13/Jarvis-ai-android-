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

/** Device-only frame-pacing probe; never downloads the verified local model. */
@RunWith(AndroidJUnit4::class)
class LiteRtGpuFrameStabilityTest {
    private data class InferenceWindow(val startNanos: Long, val endNanos: Long, val decodedTokens: Int?)

    @Test
    fun localInferenceMeasuresCompleteColdAndWarmFramePacing() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(
            "Install the verified local model before running the physical-device frame test.",
            JarvisLocalModelManager.isInstalled(context)
        )
        val frameTimes = Collections.synchronizedList(mutableListOf<Long>())
        val frameThread = HandlerThread("jarvis-frame-metrics").apply { start() }
        val provider = LiteRtLocalAiProvider(context)
        try {
            ActivityScenario.launch(MainActivity::class.java).use { scenario ->
                scenario.onActivity { activity ->
                    activity.window.addOnFrameMetricsAvailableListener({ _, metrics, _ ->
                        val duration = metrics.getMetric(FrameMetrics.TOTAL_DURATION)
                        if (duration > 0L) {
                            frameTimes += metrics.getMetric(FrameMetrics.INTENDED_VSYNC_TIMESTAMP) + duration
                        }
                    }, Handler(frameThread.looper))
                }
                Thread.sleep(500)
                val cold = measureInference(provider, "Reply with this exact marker and no extra text: JARVIS-COLD-FRAME-OK")
                Thread.sleep(500)
                val warm = measureInference(provider, "Reply with this exact marker and no extra text: JARVIS-WARM-FRAME-OK")
                Thread.sleep(500)

                val frames = synchronized(frameTimes) { frameTimes.distinct().sorted() }
                assertTrue("FrameMetrics did not capture enough frames.", frames.size >= 6)
                val coldGap = longestFrameGapWithin(frames, cold.startNanos, cold.endNanos)
                val warmGap = longestFrameGapWithin(frames, warm.startNanos, warm.endNanos)
                val backend = provider.backendDescription()
                val gpuQualification = if (backend.startsWith("GPU")) "MEASURED" else "NOT_MEASURED_CPU_BACKEND"
                val line = "JARVIS_FRAME_STABILITY backend=$backend gpu_qualification=$gpuQualification " +
                    "cold_gap_ms=${coldGap / 1_000_000L} warm_gap_ms=${warmGap / 1_000_000L} " +
                    "cold_inference_ms=${(cold.endNanos - cold.startNanos) / 1_000_000L} " +
                    "warm_inference_ms=${(warm.endNanos - warm.startNanos) / 1_000_000L} " +
                    "cold_decoded_tokens=${cold.decodedTokens} warm_decoded_tokens=${warm.decodedTokens}"
                Log.i("JARVIS_FRAME_STABILITY", line)
                assertTrue("$line (cold target <= 50 ms)", coldGap <= 50_000_000L)
                assertTrue("$line (warm target <= 50 ms)", warmGap <= 50_000_000L)
            }
        } finally {
            runBlocking { provider.shutdown() }
            frameThread.quitSafely()
        }
    }

    private fun measureInference(provider: LiteRtLocalAiProvider, prompt: String): InferenceWindow {
        val start = System.nanoTime()
        val answer = runBlocking { provider.generate(prompt) }
        val end = System.nanoTime()
        assertTrue("The local model returned an empty answer.", answer.isNotBlank())
        val decodedTokens = provider.lastDecodedTokenCountForDiagnostics()
        assertTrue(
            "LiteRT-LM did not report a positive decoded-token count: $decodedTokens",
            decodedTokens != null && decodedTokens in 1 until JarvisLocalModelPolicy.MAX_OUTPUT_TOKENS
        )
        return InferenceWindow(start, end, decodedTokens)
    }

    private fun longestFrameGapWithin(frames: List<Long>, start: Long, end: Long): Long {
        assertTrue("No pre-inference frame was captured.", frames.any { it <= start })
        assertTrue("No post-inference frame was captured.", frames.any { it >= end })
        var longest = 0L
        frames.zipWithNext().forEach { (first, next) ->
            val overlapStart = maxOf(first, start)
            val overlapEnd = minOf(next, end)
            if (overlapEnd > overlapStart) longest = maxOf(longest, overlapEnd - overlapStart)
        }
        check(longest > 0L) { "No frame interval overlapped the inference window." }
        return longest
    }
}
