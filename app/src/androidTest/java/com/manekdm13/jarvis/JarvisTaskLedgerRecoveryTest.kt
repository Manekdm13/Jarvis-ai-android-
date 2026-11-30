package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * Verifies durable task-state behavior across fresh engine instances.
 * This is ledger persistence coverage, not a claim that Android process death
 * or reboot was physically induced by this test.
 */
class JarvisTaskLedgerRecoveryTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun inProgressTaskCanBeRecoveredFromEncryptedLedgerByFreshEngine() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Research recovery test ${System.currentTimeMillis()}")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertTrue("First worker claim should succeed", engine.claimForExecution(task.id))

            // Constructing a new engine forces a reload from persisted encrypted preferences.
            val recoveredEngine = JarvisTaskEngine(context)
            val recovered = recoveredEngine.load().firstOrNull { it.id == task.id }
            assertNotNull("Task must survive a fresh engine instance", recovered)
            assertEquals(JarvisTaskStatus.IN_PROGRESS, recovered?.status)
            val claimTime = System.currentTimeMillis()
            assertFalse("A second engine must not claim an actively leased task",
                recoveredEngine.claimForExecution(task.id, claimTime + 1_000L))
            assertTrue("An expired lease must permit interrupted-task recovery",
                recoveredEngine.claimForExecution(task.id, claimTime + 31 * 60 * 1_000L))
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun sensitiveTaskRecoveryStillRequiresPersistedApproval() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Send an email recovery approval test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertFalse("Sensitive task must not run without approval",
                engine.claimForExecution(task.id))

            val afterCheckpoint = JarvisTaskEngine(context)
            assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL,
                afterCheckpoint.load().first { it.id == task.id }.status)
            assertNotNull(afterCheckpoint.approveForExecution(task.id))

            val recoveredApproved = JarvisTaskEngine(context)
            assertTrue("Persisted one-time approval should permit resumed task",
                recoveredApproved.claimForExecution(task.id))
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun cancellationCannotBeOverwrittenByLateWorkerCompletion() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Cancellation race recovery test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertTrue(engine.claimForExecution(task.id))
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.CANCELLED))
            assertFalse("Late completion must not overwrite cancellation",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "late result"))
            assertEquals(JarvisTaskStatus.CANCELLED,
                JarvisTaskEngine(context).load().first { it.id == task.id }.status)
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun concurrentEngineInstancesCannotClaimTheSameTask() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Concurrent lease claim test")
        val start = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(2)
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            val first = pool.submit<Boolean> {
                start.await()
                JarvisTaskEngine(context).claimForExecution(task.id)
            }
            val second = pool.submit<Boolean> {
                start.await()
                JarvisTaskEngine(context).claimForExecution(task.id)
            }
            start.countDown()
            val claims = listOf(first.get(10, java.util.concurrent.TimeUnit.SECONDS),
                second.get(10, java.util.concurrent.TimeUnit.SECONDS))
            assertEquals("Exactly one concurrent worker may acquire the lease", 1, claims.count { it })
        } finally {
            pool.shutdownNow()
            engine.delete(task.id)
        }
    }
}
