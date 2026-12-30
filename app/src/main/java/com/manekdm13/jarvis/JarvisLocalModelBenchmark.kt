package com.manekdm13.jarvis

import android.app.ActivityManager
import android.content.Context
import android.os.Debug
import android.os.SystemClock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * A strictly local functional smoke test for the current Android device.
 *
 * It never calls the gateway. The first generation measures cold engine
 * initialization plus inference; the second measures warm inference. This
 * smoke test is not, by itself, a full GPU/thermal/battery device qualification.
 */
internal object JarvisLocalModelBenchmark {
    suspend fun run(
        context: Context,
        provider: LiteRtLocalAiProvider
    ): String = withContext(Dispatchers.IO) {
        check(provider.isModelInstalled()) {
            "Download the verified offline model before running the local-device test."
        }

        val appContext = context.applicationContext
        val activityManager = appContext.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val beforeMemory = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        val beforePssBytes = Debug.getPss().toLong() * BYTES_PER_KIB
        val peakPssBytes = AtomicLong(beforePssBytes)
        val minimumAvailableRamBytes = AtomicLong(beforeMemory.availMem)
        val lowMemoryObserved = AtomicBoolean(beforeMemory.lowMemory)
        val sampling = AtomicBoolean(true)

        // PSS and available-memory sampling runs independently of the native
        // inference thread so it captures pressure while the model is decoding.
        val sampler = Thread({
            while (sampling.get()) {
                val pssBytes = Debug.getPss().toLong() * BYTES_PER_KIB
                peakPssBytes.updateAndGet { previous -> maxOf(previous, pssBytes) }

                val memory = ActivityManager.MemoryInfo()
                activityManager.getMemoryInfo(memory)
                minimumAvailableRamBytes.updateAndGet { previous -> minOf(previous, memory.availMem) }
                if (memory.lowMemory) lowMemoryObserved.set(true)

                try {
                    Thread.sleep(MEMORY_SAMPLE_INTERVAL_MS)
                } catch (_: InterruptedException) {
                    if (!sampling.get()) break
                }
            }
        }, "jarvis-local-model-memory-sampler").apply {
            isDaemon = true
            start()
        }

        var identityReply = ""
        var arithmeticReply = ""
        var coldMillis = 0L
        var warmMillis = 0L
        try {
            val coldStart = SystemClock.elapsedRealtime()
            identityReply = provider.generate(
                "Reply with this exact marker and no extra text: JARVIS-LOCAL-OK-42"
            )
            coldMillis = SystemClock.elapsedRealtime() - coldStart

            val warmStart = SystemClock.elapsedRealtime()
            arithmeticReply = provider.generate(
                "What is 19 multiplied by 23? Reply with the numeric answer."
            )
            warmMillis = SystemClock.elapsedRealtime() - warmStart
        } finally {
            sampling.set(false)
            sampler.interrupt()
            sampler.join(SAMPLER_JOIN_TIMEOUT_MS)
        }

        val afterMemory = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        val afterPssBytes = Debug.getPss().toLong() * BYTES_PER_KIB
        peakPssBytes.updateAndGet { previous -> maxOf(previous, afterPssBytes) }
        val identityPassed = identityReply.contains("JARVIS-LOCAL-OK-42", ignoreCase = true)
        val arithmeticPassed = Regex("""\b437\b""").containsMatchIn(arithmeticReply)
        val backend = provider.backendDescription()
        val functionalPassed = identityPassed && arithmeticPassed && backend != "Not loaded"

        buildString {
            appendLine("Local inference functional smoke: ${if (functionalPassed) "PASS" else "CHECK"}")
            appendLine("Full device qualification: NOT ESTABLISHED by this smoke test")
            appendLine("Model: ${JarvisLocalModelManager.MODEL_DISPLAY_NAME}")
            appendLine("Actual backend: $backend")
            appendLine("Cold start + first reply: ${coldMillis} ms")
            appendLine("Warm arithmetic reply: ${warmMillis} ms")
            appendLine("Marker response: ${if (identityPassed) "PASS" else "CHECK"}")
            appendLine("19 × 23 = 437: ${if (arithmeticPassed) "PASS" else "CHECK"}")
            appendLine("Process PSS before/peak/after: ${formatMiB(beforePssBytes)} / ${formatMiB(peakPssBytes.get())} / ${formatMiB(afterPssBytes)}")
            appendLine("Android-reported total system RAM: ${formatMiB(beforeMemory.totalMem)}")
            appendLine("Android-reported available RAM before/minimum/after: ${formatMiB(beforeMemory.availMem)} / ${formatMiB(minimumAvailableRamBytes.get())} / ${formatMiB(afterMemory.availMem)}")
            appendLine("Android low-memory flag observed: ${lowMemoryObserved.get() || afterMemory.lowMemory}")
            appendLine("Not measured here: sustained GPU frame pacing, thermal throttling, or battery endurance.")
            appendLine("No cloud AI or browser request was used.")
        }
    }

    private fun formatMiB(bytes: Long): String =
        String.format(Locale.ROOT, "%.0f MiB", bytes.toDouble() / (1024.0 * 1024.0))

    private const val BYTES_PER_KIB = 1024L
    private const val MEMORY_SAMPLE_INTERVAL_MS = 200L
    private const val SAMPLER_JOIN_TIMEOUT_MS = 1_000L
}
