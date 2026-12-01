package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.Data
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Exercises the app's real persisted WorkManager unique-work database in
 * instrumentation. The one-day delay keeps the worker enqueued,
 * so duplicate scheduling is tested without contacting the AI gateway.
 */
class JarvisWorkManagerRecoveryTest {
    @Test
    fun repeatedEnqueueForSameTaskKeepsOneDurableWorkRequest() {
        // Use the app's real WorkManager singleton and persisted database,
        // not a simulated scheduler or a separate test database.
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val workManager = WorkManager.getInstance(context)
        val taskId = "recovery-test-${UUID.randomUUID()}"
        val uniqueName = JarvisTaskScheduler.uniqueWorkName(taskId)

        try {
            val input = Data.Builder().putString(JarvisTaskWorker.KEY_TASK_ID, taskId).build()
            val first = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
                .setInputData(input)
                .setInitialDelay(1, TimeUnit.DAYS)
                .build()
            val duplicate = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
                .setInputData(input)
                .setInitialDelay(1, TimeUnit.DAYS)
                .build()

            JarvisTaskScheduler.enqueueUnique(workManager, taskId, first)
            JarvisTaskScheduler.enqueueUnique(workManager, taskId, duplicate)

            val infos = workManager.getWorkInfosForUniqueWork(uniqueName).get(10, TimeUnit.SECONDS)
            assertEquals("KEEP must leave only one queued request for a task", 1, infos.size)
            assertEquals("The original request must be retained", first.id, infos.single().id)
            assertNotEquals("The duplicate must not replace the original request", duplicate.id, infos.single().id)
        } finally {
            workManager.cancelUniqueWork(uniqueName).result.get(10, TimeUnit.SECONDS)
        }
    }
    @Test
    fun startupRecoverySelectsOnlyPersistedInProgressTasks() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val engine = JarvisTaskEngine(context)
        // Other instrumentation tests may leave legitimate in-progress ledger
        // entries. Recovery must include them rather than assuming an empty store.
        val preexistingInProgress = engine.load()
            .filter { it.status == JarvisTaskStatus.IN_PROGRESS }
            .map { it.id }
        val runnable = engine.create("Startup recovery runnable ${UUID.randomUUID()}")
        val approval = engine.create("Send an email startup approval ${UUID.randomUUID()}")
        val enqueued = mutableListOf<String>()

        try {
            engine.updateStatus(runnable.id, JarvisTaskStatus.IN_PROGRESS)
            engine.updateStatus(approval.id, JarvisTaskStatus.WAITING_FOR_APPROVAL)

            val recovered = recoverInterruptedTasks(context, engine) { taskId -> enqueued += taskId }

            val expectedRecovered = (preexistingInProgress + runnable.id).distinct().sorted()
            assertEquals(expectedRecovered, recovered.sorted())
            assertEquals(expectedRecovered, enqueued.sorted())
            assertFalse(approval.id in recovered)
            assertEquals(
                JarvisTaskStatus.WAITING_FOR_APPROVAL,
                JarvisTaskEngine(context).load().first { it.id == approval.id }.status
            )
        } finally {
            engine.delete(runnable.id)
            engine.delete(approval.id)
        }
    }


    /**
     * Kills the actual app process from the instrumentation process, then
     * relaunches MainActivity so its onCreate recovery hook runs. The delayed
     * request must remain in WorkManager's on-disk database with the same ID.
     *
     * This proves process-death persistence/recovery on the emulator; it does
     * not simulate a device reboot.
     */
    @Test
    fun pendingWorkSurvivesAppProcessDeathAndStartupRecovery() {
        val instrumentation = InstrumentationRegistry.getInstrumentation()
        val context = instrumentation.targetContext
        val workManager = WorkManager.getInstance(context)
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Process death recovery " + UUID.randomUUID())
        val uniqueName = JarvisTaskScheduler.uniqueWorkName(task.id)
        val request = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
            .setInputData(Data.Builder().putString(JarvisTaskWorker.KEY_TASK_ID, task.id).build())
            .setInitialDelay(1, TimeUnit.DAYS)
            .build()

        fun shell(command: String): String {
            return instrumentation.uiAutomation.executeShellCommand(command).use { descriptor ->
                java.io.FileInputStream(descriptor.fileDescriptor).bufferedReader().use { it.readText() }
            }
        }

        try {
            assertEquals(JarvisTaskStatus.IN_PROGRESS, engine.updateStatus(
                task.id, JarvisTaskStatus.IN_PROGRESS
            )?.status)
            JarvisTaskScheduler.enqueueUnique(workManager, task.id, request)

            val beforeDeath = workManager.getWorkInfosForUniqueWork(uniqueName)
                .get(10, TimeUnit.SECONDS)
            assertEquals(1, beforeDeath.size)
            assertEquals(request.id, beforeDeath.single().id)
            assertEquals(androidx.work.WorkInfo.State.ENQUEUED, beforeDeath.single().state)

            shell("am force-stop " + context.packageName)
            val launchOutput = shell("am start -n " + context.packageName + "/.MainActivity")
            assertTrue("MainActivity must relaunch after the app process is killed: " + launchOutput,
                launchOutput.contains("Starting") || launchOutput.contains("already running"))

            // MainActivity.onCreate invokes recovery. KEEP must preserve the existing request.
            var afterRestart: List<androidx.work.WorkInfo> = emptyList()
            repeat(20) {
                afterRestart = workManager.getWorkInfosForUniqueWork(uniqueName)
                    .get(10, TimeUnit.SECONDS)
                if (afterRestart.size != 1) Thread.sleep(250)
            }
            assertEquals("The durable request must still exist after process restart", 1, afterRestart.size)
            assertEquals("Recovery must not replace the original persisted request",
                request.id, afterRestart.single().id)
            assertEquals(androidx.work.WorkInfo.State.ENQUEUED, afterRestart.single().state)
            assertTrue("The interrupted task must remain in the encrypted ledger",
                JarvisTaskEngine(context).load().any {
                    it.id == task.id && it.status == JarvisTaskStatus.IN_PROGRESS
                })
        } finally {
            workManager.cancelUniqueWork(uniqueName).result.get(10, TimeUnit.SECONDS)
            engine.delete(task.id)
        }
    }

}
