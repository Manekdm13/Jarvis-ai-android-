package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkManager
import androidx.work.Data
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Exercises WorkManager's real unique-work database in an isolated
 * instrumentation context. The one-day delay keeps the worker enqueued,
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
            assertEquals("Only the opaque task ID is passed to the request", taskId,
                first.inputData.getString(JarvisTaskWorker.KEY_TASK_ID))
        } finally {
            workManager.cancelUniqueWork(uniqueName).result.get(10, TimeUnit.SECONDS)
        }
    }
}
