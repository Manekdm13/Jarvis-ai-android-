package com.manekdm13.jarvis

import android.app.ActivityManager
import android.content.Context
import android.os.BatteryManager
import android.os.Build
import android.os.Debug
import android.os.PowerManager
import android.os.SystemClock
import android.util.Log
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

/**
 * Target-device qualification harness. CI emulators skip the real-model case
 * unless the pinned model has been explicitly installed in the test app's
 * private files directory. This never downloads a model or contacts a gateway.
 */
class LocalModelDeviceQualificationTest {
    @Test(timeout = 180_000)
    fun installedModelGeneratesEnglishAndUrduWithoutNetworkFallback() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val hadPreviousMode = preferences.contains("ai_mode")
        val previousMode = preferences.getString("ai_mode", null)
        val modelManager = LocalModelManager(context)

        assumeTrue(
            "Pinned local model is not installed in this test app; target-device inference qualification was skipped.",
            modelManager.modelFile.isFile
        )
        assertTrue(
            "An installed model must pass its pinned size and SHA-256 check.",
            modelManager.verifyInstalledModel()
        )

        val activityManager = context.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val memoryBefore = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        assertTrue(
            "Insufficient available RAM for the configured local model resource policy.",
            LocalModelResourcePolicy.canInitialize(memoryBefore.availMem, memoryBefore.lowMemory)
        )
        val batteryManager = context.getSystemService(Context.BATTERY_SERVICE) as BatteryManager
        val batteryBefore = batteryManager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)

        preferences.edit().putString("ai_mode", "OFFLINE_ONLY").commit()
        val provider = LiteRtLocalAiProvider(context, modelManager)
        try {
            val pssBeforeKb = Debug.getPss()
            val englishStart = SystemClock.elapsedRealtime()
            val english = provider.generate("Answer in English: what is 2 + 2? Keep the answer short.")
            val englishElapsedMs = SystemClock.elapsedRealtime() - englishStart
            assertTrue("English local response must not be blank.", english.isNotBlank())
            assertTrue(
                "The English arithmetic check must include the correct result.",
                Regex("\\b4\\b").containsMatchIn(english)
            )

            val urduStart = SystemClock.elapsedRealtime()
            val urdu = provider.generate("اردو میں جواب دیں: پاکستان کا دارالحکومت کون سا ہے؟")
            val urduElapsedMs = SystemClock.elapsedRealtime() - urduStart
            assertTrue("Urdu local response must not be blank.", urdu.isNotBlank())
            val normalizedUrdu = urdu.replace("\\s+".toRegex(), "").lowercase()
            assertTrue(
                "The Urdu test must answer Islamabad, not merely emit arbitrary text.",
                normalizedUrdu.contains("اسلامآباد") ||
                    normalizedUrdu.contains("اسلاماباد") ||
                    normalizedUrdu.contains("islamabad")
            )
            assertTrue(
                "The Urdu response must include Urdu script.",
                urdu.any { it in '\\u0600'..'\\u06FF' }
            )

            val memoryAfter = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
            val pssAfterKb = Debug.getPss()
            val batteryAfter = batteryManager.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY)
            val thermalStatus = if (Build.VERSION.SDK_INT >= 29) {
                (context.getSystemService(Context.POWER_SERVICE) as PowerManager).currentThermalStatus
            } else {
                -1
            }
            Log.i(
                "JARVIS_MODEL_QUAL",
                "model_bytes=${modelManager.modelFile.length()} " +
                    "available_ram_before_bytes=${memoryBefore.availMem} " +
                    "available_ram_after_bytes=${memoryAfter.availMem} " +
                    "pss_before_kb=$pssBeforeKb pss_after_kb=$pssAfterKb " +
                    "english_ms=$englishElapsedMs english_chars=${english.length} " +
                    "urdu_ms=$urduElapsedMs urdu_chars=${urdu.length} " +
                    "battery_before_pct=$batteryBefore battery_after_pct=$batteryAfter " +
                    "thermal_status=$thermalStatus mode=${preferences.getString("ai_mode", null)}"
            )
            assertFalse("Offline-only mode must remain active during local inference.",
                AiNetworkPolicy.isOnlineAiAllowed(preferences.getString("ai_mode", "AUTO")))
        } finally {
            provider.shutdown()
            if (hadPreviousMode && previousMode != null) preferences.edit().putString("ai_mode", previousMode).commit()
            else preferences.edit().remove("ai_mode").commit()
        }
    }

    @Test
    fun onlineOnlyRejectsLocalInferenceBeforeModelInitialization() = runBlocking {
        // Use the instrumentation package's isolated preferences: this policy
        // test must not modify the installed app owner's settings.
        val context = InstrumentationRegistry.getInstrumentation().context
        val preferences = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val hadPreviousMode = preferences.contains("ai_mode")
        val previousMode = preferences.getString("ai_mode", null)
        preferences.edit().putString("ai_mode", "ONLINE_ONLY").commit()
        val provider = LiteRtLocalAiProvider(context, LocalModelManager(context))
        try {
            val error = runCatching { provider.generate("This must never use local inference.") }.exceptionOrNull()
            assertTrue(error is IllegalStateException)
            assertTrue(error?.message.orEmpty().contains("Online-only"))
        } finally {
            provider.shutdown()
            if (hadPreviousMode && previousMode != null) preferences.edit().putString("ai_mode", previousMode).commit()
            else preferences.edit().remove("ai_mode").commit()
        }
    }
}
