package com.manekdm13.jarvis

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.WorkInfo
import androidx.work.WorkManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.TimeUnit

/**
 * Two-phase emulator test driven by CI around an actual emulator reboot.
 *
 * The first method queues production work while airplane mode is enabled.
 * CI reboots the emulator between methods. The second method verifies the
 * encrypted task ledger and WorkManager's persistent unique-work row survived,
 * then restores connectivity and verifies the production worker resumes.
 */
@RunWith(AndroidJUnit4::class)
class JarvisWorkManagerRebootTest {
    @Test
    fun enqueueRecoveryTaskBeforeDeviceRestart() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences(JarvisTaskEngine.PREFERENCES_NAME, Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
            .edit().remove("ai_gateway_url").commit()

        val task = JarvisTaskEngine(context).create("CI WorkManager reboot recovery probe")
        assertNotNull(JarvisTaskEngine(context).updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
        JarvisTaskScheduler.enqueue(context, task.id)

        val uniqueName = "jarvis-task-${task.id}"
        val infos = WorkManager.getInstance(context)
            .getWorkInfosForUniqueWork(uniqueName).get(15, TimeUnit.SECONDS)
        assertEquals("One durable WorkManager request must be stored", 1, infos.size)
        assertEquals("Offline constraints should keep work queued", WorkInfo.State.ENQUEUED, infos.single().state)

        context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .edit().putString(KEY_TASK_ID, task.id).commit()
    }

    @Test
    fun verifyRecoveryAfterDeviceRestartAndResumeWhenNetworkReturns() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val taskId = context.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
            .getString(KEY_TASK_ID, null)
        assertNotNull("The pre-reboot task marker must survive", taskId)
        val id = requireNotNull(taskId)

        assertEquals(JarvisTaskStatus.IN_PROGRESS, JarvisTaskEngine(context)
            .load().single { it.id == id }.status)

        val workManager = WorkManager.getInstance(context)
        val uniqueName = "jarvis-task-$id"
        var infos = workManager.getWorkInfosForUniqueWork(uniqueName).get(15, TimeUnit.SECONDS)
        assertEquals("The WorkManager request must survive reboot without duplication", 1, infos.size)
        assertEquals(WorkInfo.State.ENQUEUED, infos.single().state)

        // Turn airplane mode off from the instrumentation shell. The worker has
        // no gateway URL by design, so it should execute and persist a controlled failure.
        instrumentation.uiAutomation.executeShellCommand("settings put global airplane_mode_on 0").close()
        instrumentation.uiAutomation.executeShellCommand(
            "am broadcast -a android.intent.action.AIRPLANE_MODE --ez state false"
        ).close()

        val deadline = android.os.SystemClock.elapsedRealtime() + 30_000L
        do {
            infos = workManager.getWorkInfosForUniqueWork(uniqueName).get(5, TimeUnit.SECONDS)
            if (infos.single().state.isFinished) break
            Thread.sleep(250)
        } while (android.os.SystemClock.elapsedRealtime() < deadline)

        assertEquals("Recovered production work should execute after connectivity returns",
            WorkInfo.State.FAILED, infos.single().state)
        assertEquals(JarvisTaskStatus.FAILED,
            JarvisTaskEngine(context).load().single { it.id == id }.status)
    }

    private companion object {
        const val PREFS = "jarvis_workmanager_reboot_test"
        const val KEY_TASK_ID = "task_id"
    }
}
