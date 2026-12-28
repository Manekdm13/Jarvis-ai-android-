package com.manekdm13.jarvis

import android.Manifest
import android.app.Notification
import android.app.NotificationManager
import android.content.Context
import android.os.SystemClock
import android.speech.SpeechRecognizer
import androidx.test.core.app.ActivityScenario
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.test.rule.GrantPermissionRule
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Exercises the real foreground-service boundary, not the pure voice-state reducer.
 * The app Activity remains visible while Android applies microphone FGS start rules.
 */
@RunWith(AndroidJUnit4::class)
class JarvisVoiceSessionServiceIntegrationTest {
    @get:Rule
    val permissions: GrantPermissionRule = GrantPermissionRule.grant(
        Manifest.permission.RECORD_AUDIO,
        Manifest.permission.POST_NOTIFICATIONS
    )

    private val context: Context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun visibleCallCreatesOngoingNotificationAndNotificationStopEndsService() {
        assumeTrue(
            "This emulator image must provide an Android speech-recognition service.",
            SpeechRecognizer.isRecognitionAvailable(context)
        )

        val previousMode = JarvisAiModePreferences.current(context)
        JarvisAiModePreferences.save(context, AiMode.AUTO)
        try {
            ActivityScenario.launch(MainActivity::class.java).use {
                val notifications = context.getSystemService(NotificationManager::class.java)
                val start = JarvisVoiceSessionService.startIntent(context, "en-US")

                try {
                    context.startForegroundService(start)

                    val active = waitFor(12_000) {
                        notifications.activeNotifications.firstOrNull { it.id == 7301 }
                    }
                    assertNotNull("Starting a call must publish its foreground notification.", active)

                    val notification = requireNotNull(active).notification
                    assertTrue(
                        "The microphone session notification must remain ongoing.",
                        notification.flags and Notification.FLAG_ONGOING_EVENT != 0
                    )
                    assertTrue(
                        "The notification must expose an explicit Stop call action.",
                        notification.actions.orEmpty().any { it.title?.toString() == "Stop call" }
                    )

                    val stopAction = notification.actions.orEmpty()
                        .firstOrNull { it.title?.toString() == "Stop call" }
                    assertNotNull("Stop call action must have a PendingIntent.", stopAction?.actionIntent)
                    requireNotNull(stopAction?.actionIntent).send()

                    val removed = waitFor(8_000) {
                        notifications.activeNotifications.none { it.id == 7301 }
                    }
                    assertTrue(
                        "Using the notification Stop action must remove the foreground session notification.",
                        removed == true
                    )
                } finally {
                    // Keep the emulator clean even if an assertion fails.
                    runCatching { context.startService(JarvisVoiceSessionService.stopIntent(context)) }
                }
            }
        } finally {
            JarvisAiModePreferences.save(context, previousMode)
        }
    }

    private fun <T : Any> waitFor(timeoutMs: Long, condition: () -> T?): T? {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        do {
            val result = runCatching(condition).getOrNull()
            if (result != null && result != false) return result
            SystemClock.sleep(100)
        } while (SystemClock.elapsedRealtime() < deadline)
        return runCatching(condition).getOrNull()
    }
}
