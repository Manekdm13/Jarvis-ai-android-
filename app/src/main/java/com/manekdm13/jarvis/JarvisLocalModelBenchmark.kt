package com.manekdm13.jarvis

import android.app.ActivityManager
import android.content.Context
import android.os.Debug
import android.os.SystemClock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.util.Locale

/**
 * A strictly local qualification run for the current Android device.
 *
 * It never calls the gateway. The first generation measures cold engine
 * initialization plus inference; the second measures warm inference.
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
        val beforePssKiB = Debug.getPss()

        val coldStart = SystemClock.elapsedRealtime()
        val identityReply = provider.generate(
            "Reply with this exact marker and no extra text: JARVIS-LOCAL-OK-42"
        )
        val coldMillis = SystemClock.elapsedRealtime() - coldStart

        val warmStart = SystemClock.elapsedRealtime()
        val arithmeticReply = provider.generate(
            "What is 19 multiplied by 23? Reply with the numeric answer."
        )
        val warmMillis = SystemClock.elapsedRealtime() - warmStart

        val afterMemory = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        val afterPssKiB = Debug.getPss()
        val identityPassed = identityReply.contains("JARVIS-LOCAL-OK-42", ignoreCase = true)
        val arithmeticPassed = Regex("""\b437\b""").containsMatchIn(arithmeticReply)
        val backend = provider.backendDescription()

        buildString {
            appendLine("On-device model qualification: ${if (identityPassed && arithmeticPassed) "PASS" else "CHECK"}")
            appendLine("Model: ${JarvisLocalModelManager.MODEL_DISPLAY_NAME}")
            appendLine("Actual backend: $backend")
            appendLine("Cold start + first reply: ${coldMillis} ms")
            appendLine("Warm arithmetic reply: ${warmMillis} ms")
            appendLine("Marker response: ${if (identityPassed) "PASS" else "CHECK"}")
            appendLine("19 × 23 = 437: ${if (arithmeticPassed) "PASS" else "CHECK"}")
            appendLine("Process PSS before/after: ${formatMiB(beforePssKiB * 1024L)} / ${formatMiB(afterPssKiB * 1024L)}")
            appendLine("Android-reported total system RAM: ${formatMiB(beforeMemory.totalMem)}")
            appendLine("Android-reported available RAM before/after: ${formatMiB(beforeMemory.availMem)} / ${formatMiB(afterMemory.availMem)}")
            appendLine("Android low-memory flag after run: ${afterMemory.lowMemory}")
            appendLine("No cloud AI or browser request was used.")
        }
    }

    private fun formatMiB(bytes: Long): String =
        String.format(Locale.ROOT, "%.0f MiB", bytes.toDouble() / (1024.0 * 1024.0))
}
