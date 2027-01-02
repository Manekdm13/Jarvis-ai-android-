package com.manekdm13.jarvis

import android.content.Context
import android.util.AtomicFile
import androidx.test.platform.app.InstrumentationRegistry
import androidx.work.Data
import androidx.work.OneTimeWorkRequestBuilder
import androidx.work.WorkInfo
import androidx.work.WorkManager
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.util.UUID
import java.util.concurrent.TimeUnit

/**
 * Host-orchestrated process-death test.
 *
 * The normal connected test suite skips these methods. CI invokes prepareCheckpoint,
 * force-stops/relaunches the target app from the host shell (outside instrumentation),
 * then invokes verifyAfterRestart in a fresh instrumentation session.
 */
class JarvisProcessDeathHarnessTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    private val checkpoint
        get() = context.getSharedPreferences("jarvis_process_death_harness", Context.MODE_PRIVATE)

    @Test
    fun prepareCheckpoint() {
        assumeTrue(
            "Run only from the CI host's prepare phase",
            InstrumentationRegistry.getArguments().getString("jarvisRecoveryPhase") == "prepare"
        )

        val engine = JarvisTaskEngine(context)
        val workManager = WorkManager.getInstance(context)
        val consentPreferences = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val withdrawalMarker = File(
            context.noBackupFilesDir,
            JarvisNotificationListener.WITHDRAWAL_MARKER_FILE
        )
        val task = engine.create("Host-orchestrated process death " + UUID.randomUUID())
        val uniqueName = JarvisTaskScheduler.uniqueWorkName(task.id)
        val request = OneTimeWorkRequestBuilder<JarvisTaskWorker>()
            .setInputData(Data.Builder().putString(JarvisTaskWorker.KEY_TASK_ID, task.id).build())
            .setInitialDelay(1, TimeUnit.DAYS)
            .build()

        try {
            // Leave a stale accepted preference beside a durable withdrawal marker.
            // The host will force-stop the app and a fresh process must still deny consent.
            assertTrue(JarvisNotificationListener.setDisclosureConsent(context, true))
            assertTrue(consentPreferences.getBoolean(JarvisNotificationListener.CONSENT_PREFERENCE_KEY, false))
            val atomicMarker = AtomicFile(withdrawalMarker)
            val markerStream = atomicMarker.startWrite()
            markerStream.write("host-process-death-withdrawal".toByteArray(Charsets.UTF_8))
            atomicMarker.finishWrite(markerStream)
            assertTrue(withdrawalMarker.isFile)
            assertFalse(JarvisNotificationListener.hasDisclosureConsent(context))

            assertEquals(
                JarvisTaskStatus.IN_PROGRESS,
                engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)?.status
            )
            JarvisTaskScheduler.enqueueUnique(workManager, task.id, request)
            val beforeDeath = workManager.getWorkInfosForUniqueWork(uniqueName).get(10, TimeUnit.SECONDS)
            assertEquals(1, beforeDeath.size)
            assertEquals(request.id, beforeDeath.single().id)
            assertEquals(WorkInfo.State.ENQUEUED, beforeDeath.single().state)

            assertTrue(
                "The process-death checkpoint must be durably saved",
                checkpoint.edit()
                    .putString("task_id", task.id)
                    .putString("work_id", request.id.toString())
                    .putString("unique_name", uniqueName)
                    .commit()
            )
        } catch (error: Throwable) {
            workManager.cancelUniqueWork(uniqueName)
            engine.delete(task.id)
            AtomicFile(withdrawalMarker).delete()
            consentPreferences.edit()
                .putBoolean(JarvisNotificationListener.CONSENT_PREFERENCE_KEY, false)
                .commit()
            JarvisNotificationListener.resetInMemoryWithdrawalForTests()
            throw error
        }
    }

    @Test
    fun verifyAfterRestart() {
        assumeTrue(
            "Run only from the CI host's verify phase",
            InstrumentationRegistry.getArguments().getString("jarvisRecoveryPhase") == "verify"
        )

        val taskId = checkpoint.getString("task_id", null)
        val expectedWorkId = checkpoint.getString("work_id", null)
        val uniqueName = checkpoint.getString("unique_name", null)
        assertNotNull("Prepare phase must persist a task ID", taskId)
        assertNotNull("Prepare phase must persist a WorkManager ID", expectedWorkId)
        assertNotNull("Prepare phase must persist the unique work name", uniqueName)
        val savedTaskId = requireNotNull(taskId)
        val savedWorkId = requireNotNull(expectedWorkId)
        val savedUniqueName = requireNotNull(uniqueName)

        val engine = JarvisTaskEngine(context)
        val workManager = WorkManager.getInstance(context)
        val consentPreferences = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        val withdrawalMarker = File(
            context.noBackupFilesDir,
            JarvisNotificationListener.WITHDRAWAL_MARKER_FILE
        )
        try {
            assertTrue("The withdrawal marker must survive a real app process restart", withdrawalMarker.isFile)
            assertFalse(
                "A stale accepted preference must not restore consent in the new process",
                JarvisNotificationListener.hasDisclosureConsent(context)
            )
            assertTrue(
                JarvisNotificationListener.digest(context).startsWith(
                    "Review and accept the notification-access disclosure"
                )
            )

            // MainActivity has already run its startup hook; this second reconciliation
            // verifies that startup recovery remains idempotent under KEEP semantics.
            val recovered = recoverInterruptedTasks(context, engine)
            assertTrue("The interrupted task must be selected for recovery", savedTaskId in recovered)

            val infos = workManager.getWorkInfosForUniqueWork(savedUniqueName).get(10, TimeUnit.SECONDS)
            assertEquals("Exactly one durable request must remain after restart", 1, infos.size)
            assertEquals(savedWorkId, infos.single().id.toString())
            assertEquals(WorkInfo.State.ENQUEUED, infos.single().state)

            val persistedTask = engine.load().firstOrNull { it.id == savedTaskId }
            assertNotNull("The encrypted task ledger must survive process death", persistedTask)
            assertEquals(JarvisTaskStatus.IN_PROGRESS, persistedTask?.status)
        } finally {
            workManager.cancelUniqueWork(savedUniqueName).result.get(10, TimeUnit.SECONDS)
            engine.delete(savedTaskId)
            checkpoint.edit().clear().commit()
            AtomicFile(withdrawalMarker).delete()
            consentPreferences.edit()
                .putBoolean(JarvisNotificationListener.CONSENT_PREFERENCE_KEY, false)
                .commit()
            JarvisNotificationListener.resetInMemoryWithdrawalForTests()
        }
    }
}
