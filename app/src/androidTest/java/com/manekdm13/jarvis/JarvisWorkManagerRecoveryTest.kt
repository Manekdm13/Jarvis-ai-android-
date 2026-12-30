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
        val previousMode = JarvisAiModePreferences.current(context)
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
            // Recovery scheduling is an online action; opt in explicitly for this test.
            JarvisAiModePreferences.save(context, AiMode.AUTO)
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
            JarvisAiModePreferences.save(context, previousMode)
        }
    }



}
