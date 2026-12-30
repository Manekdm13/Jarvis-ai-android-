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
    fun startupRecoveryRefusesUnreadableLedgerAndPreservesOriginalData() {
        val preferences = context.getSharedPreferences("jarvis_task_ledger", android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        val malformed = "[{}]"
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", malformed).commit()
            val engine = JarvisTaskEngine(context)
            var blocked = false
            try {
                recoverInterruptedTasks(context, engine) {
                    throw AssertionError("Recovery must not enqueue from an unreadable ledger")
                }
            } catch (_: IllegalStateException) {
                blocked = true
            }
            assertTrue("Recovery must report an unreadable ledger", blocked)
            assertNotNull(engine.loadError)
            var claimBlocked = false
            try {
                engine.claimForExecution("missing-task")
            } catch (_: IllegalStateException) {
                claimBlocked = true
            }
            assertTrue("Execution claims must fail loudly when the ledger is unreadable", claimBlocked)
            var creationBlocked = false
            try {
                engine.create("Must not overwrite corrupted ledger")
            } catch (_: IllegalStateException) {
                creationBlocked = true
            }
            assertTrue("New tasks must not overwrite corrupted ledger data", creationBlocked)
            assertEquals("Malformed legacy data must remain intact", malformed,
                preferences.getString("tasks_v1", null))
        } finally {
            val editor = preferences.edit()
            if (encryptedOriginal == null) editor.remove("tasks_ciphertext_v2") else editor.putString("tasks_ciphertext_v2", encryptedOriginal)
            if (legacyOriginal == null) editor.remove("tasks_v1") else editor.putString("tasks_v1", legacyOriginal)
            editor.commit()
        }
    }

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
    fun offlineOnlyRecoveryPausesApprovedTasksInsteadOfAutoResumingThem() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previousMode = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Offline-only pause recovery test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertTrue(engine.claimForExecution(task.id))
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)

            val recovered = recoverInterruptedTasks(context, JarvisTaskEngine(context)) {
                throw AssertionError("Offline-only recovery must not enqueue network work")
            }
            assertTrue(recovered.contains(task.id))

            val paused = JarvisTaskEngine(context).load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.PLANNED, paused.status)
            assertFalse("Offline pause clears the one-time background approval", paused.approvalGranted)
            assertEquals(
                "Paused in Offline-only mode. Its one-time approval and execution lease were cleared; review and start it again when ready.",
                paused.notes
            )
        } finally {
            val editor = preferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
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
    fun expiredWorkerCannotFinishOrReleaseNewerWorkersLease() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Lease fencing stale worker test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            val firstClaimTime = 1_000_000L
            val firstToken = requireNotNull(engine.claimExecutionLease(task.id, firstClaimTime))

            val firstLeaseExpiry = firstClaimTime + 30 * 60 * 1_000L
            assertFalse("An expired worker cannot commit before another worker reclaims the task",
                engine.finishIfInProgress(
                    task.id, JarvisTaskStatus.COMPLETED, "expired", firstToken, firstLeaseExpiry
                ))

            val secondClaimTime = firstLeaseExpiry + 1L
            val secondToken = requireNotNull(engine.claimExecutionLease(task.id, secondClaimTime))
            assertFalse("Old worker cannot release the newer lease",
                engine.releaseExecutionLease(task.id, firstToken))
            assertFalse("Old worker cannot commit a result after lease expiry",
                engine.finishIfInProgress(
                    task.id, JarvisTaskStatus.COMPLETED, "stale", firstToken, secondClaimTime
                ))
            assertTrue("Current worker can commit using its own active lease",
                engine.finishIfInProgress(
                    task.id, JarvisTaskStatus.COMPLETED, "fresh", secondToken, secondClaimTime
                ))
            val saved = JarvisTaskEngine(context).load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.COMPLETED, saved.status)
            assertEquals("fresh", saved.notes)
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun staleWorkerCannotCompleteAfterOfflinePauseAndFreshOwnerApproval() {
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Send an email after owner approval")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertEquals(null, engine.claimExecutionLease(task.id, ownerId = "old-worker"))
            assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL,
                engine.load().first { it.id == task.id }.status)
            val firstToken = run {
                assertTrue("First run must wait for explicit owner approval",
                    engine.approveForExecution(task.id)?.approvalGranted == true)
                requireNotNull(engine.claimExecutionLease(task.id, ownerId = "old-worker"))
            }

            assertEquals(listOf(task.id), engine.pauseInProgressForOffline())
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertEquals(null, engine.claimExecutionLease(task.id, ownerId = "new-worker"))
            assertEquals("Offline pause must revoke the old one-time approval",
                JarvisTaskStatus.WAITING_FOR_APPROVAL,
                engine.load().first { it.id == task.id }.status)
            assertTrue("A restarted sensitive task needs fresh owner approval",
                engine.approveForExecution(task.id)?.approvalGranted == true)

            // The task is IN_PROGRESS again, but the new worker has not claimed it yet.
            // A stale worker must not treat a cleared/null lease as permission to finish.
            assertFalse("Old worker cannot finish during the fresh approval-to-claim window",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "stale result", firstToken))
            val awaitingNewLease = engine.load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.IN_PROGRESS, awaitingNewLease.status)
            assertTrue(awaitingNewLease.approvalGranted)
            assertEquals(null, awaitingNewLease.executionLeaseToken)

            val secondToken = requireNotNull(engine.claimExecutionLease(task.id, ownerId = "new-worker"))
            assertFalse("Old worker cannot release the replacement worker's lease",
                engine.releaseExecutionLease(task.id, firstToken))
            assertFalse("Old worker cannot overwrite the replacement worker's result",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "stale result", firstToken))
            assertTrue("Only the newly approved worker can complete the task",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "fresh result", secondToken))
            val saved = JarvisTaskEngine(context).load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.COMPLETED, saved.status)
            assertEquals("fresh result", saved.notes)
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
            val leaseToken = requireNotNull(engine.claimExecutionLease(task.id))
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.CANCELLED))
            assertFalse("Late completion must not overwrite cancellation",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "late result", leaseToken))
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

    @Test
    fun concurrentEngineInstancesDoNotLoseTaskCreations() {
        val setup = JarvisTaskEngine(context)
        val gate = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(6)
        val createdIds = java.util.Collections.synchronizedList(mutableListOf<String>())
        try {
            val futures = (1..6).map { index ->
                pool.submit {
                    gate.await()
                    val created = JarvisTaskEngine(context).create("Concurrent creation $index")
                    createdIds += created.id
                }
            }
            gate.countDown()
            futures.forEach { it.get(10, java.util.concurrent.TimeUnit.SECONDS) }
            val persistedIds = JarvisTaskEngine(context).load().map { it.id }.toSet()
            assertEquals("Every concurrent creation must remain persisted", 6, createdIds.size)
            assertTrue("No task creation may be lost", persistedIds.containsAll(createdIds))
        } finally {
            createdIds.forEach { setup.delete(it) }
            pool.shutdownNow()
        }
    }

    @Test
    fun concurrentCancellationAndCompletionCannotOverwriteTerminalState() {
        val setup = JarvisTaskEngine(context)
        val task = setup.create("Concurrent terminal transition test")
        val gate = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(2)
        try {
            setup.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
            val leaseToken = requireNotNull(setup.claimExecutionLease(task.id))
            val completion = pool.submit<Boolean> {
                gate.await()
                JarvisTaskEngine(context).finishIfInProgress(
                    task.id, JarvisTaskStatus.COMPLETED, "done", leaseToken
                )
            }
            val cancellation = pool.submit<JarvisTask?> {
                gate.await()
                JarvisTaskEngine(context).updateStatus(task.id, JarvisTaskStatus.CANCELLED, "cancelled")
            }
            gate.countDown()
            val completed = completion.get(10, java.util.concurrent.TimeUnit.SECONDS)
            val cancelled = cancellation.get(10, java.util.concurrent.TimeUnit.SECONDS)
            val finalStatus = JarvisTaskEngine(context).load().first { it.id == task.id }.status
            if (cancelled != null) {
                assertEquals(JarvisTaskStatus.CANCELLED, finalStatus)
                assertFalse("Completion must lose if cancellation committed first", completed)
            } else {
                assertTrue("A rejected cancellation means completion committed first", completed)
                assertEquals(JarvisTaskStatus.COMPLETED, finalStatus)
            }
        } finally {
            pool.shutdownNow()
            setup.delete(task.id)
        }
    }

    @Test
    fun unreadableEncryptedLedgerIsPreservedAndWritesAreBlocked() {
        val preferences = context.getSharedPreferences("jarvis_task_ledger", android.content.Context.MODE_PRIVATE)
        val original = preferences.getString("tasks_ciphertext_v2", null)
        val corruptValue = "not-a-valid-encrypted-ledger"
        try {
            assertTrue(preferences.edit().putString("tasks_ciphertext_v2", corruptValue).commit())
            val damagedEngine = JarvisTaskEngine(context)
            assertTrue(damagedEngine.load().isEmpty())
            assertNotNull("Caller must be told recovery is needed", damagedEngine.loadError)
            assertEquals(corruptValue, preferences.getString("tasks_ciphertext_v2", null))
            var writeBlocked = false
            try {
                damagedEngine.create("Must not overwrite damaged ledger")
            } catch (_: IllegalStateException) {
                writeBlocked = true
            }
            assertTrue("Writes must be blocked while the ledger is unreadable", writeBlocked)
            assertEquals(corruptValue, preferences.getString("tasks_ciphertext_v2", null))
        } finally {
            val editor = preferences.edit()
            if (original == null) editor.remove("tasks_ciphertext_v2") else editor.putString("tasks_ciphertext_v2", original)
            editor.commit()
        }
    }

    @Test
    fun structurallyInvalidLegacyRecordIsPreservedAndBlocksWrites() {
        val preferences = context.getSharedPreferences("jarvis_task_ledger", android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        val malformedButValidJson = "[{}]"
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", malformedButValidJson).commit()
            val engine = JarvisTaskEngine(context)
            assertTrue(engine.load().isEmpty())
            assertNotNull("Invalid task records must be reported, not silently skipped", engine.loadError)
            assertEquals(malformedButValidJson, preferences.getString("tasks_v1", null))
            var writeBlocked = false
            try {
                engine.create("Must not overwrite structurally invalid legacy data")
            } catch (_: IllegalStateException) {
                writeBlocked = true
            }
            assertTrue("Writes must be blocked when any task record is malformed", writeBlocked)
            assertEquals(malformedButValidJson, preferences.getString("tasks_v1", null))
        } finally {
            val editor = preferences.edit()
            if (encryptedOriginal == null) editor.remove("tasks_ciphertext_v2") else editor.putString("tasks_ciphertext_v2", encryptedOriginal)
            if (legacyOriginal == null) editor.remove("tasks_v1") else editor.putString("tasks_v1", legacyOriginal)
            editor.commit()
        }
    }

    @Test
    fun unreadableLegacyLedgerIsNotDeletedDuringMigration() {
        val preferences = context.getSharedPreferences("jarvis_task_ledger", android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", "{broken-json").commit()
            val engine = JarvisTaskEngine(context)
            assertTrue(engine.load().isEmpty())
            assertNotNull(engine.loadError)
            assertEquals("{broken-json", preferences.getString("tasks_v1", null))
            var writeBlocked = false
            try {
                engine.create("Must not overwrite unreadable legacy data")
            } catch (_: IllegalStateException) {
                writeBlocked = true
            }
            assertTrue(writeBlocked)
            assertEquals("{broken-json", preferences.getString("tasks_v1", null))
        } finally {
            val editor = preferences.edit()
            if (encryptedOriginal == null) editor.remove("tasks_ciphertext_v2") else editor.putString("tasks_ciphertext_v2", encryptedOriginal)
            if (legacyOriginal == null) editor.remove("tasks_v1") else editor.putString("tasks_v1", legacyOriginal)
            editor.commit()
        }
    }
    @Test
    fun onlineWorkManagerStopReleasesLeaseWithoutPausingOrRevokingApproval() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Send an email after owner approval")
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertFalse("Sensitive work must wait for owner approval", engine.claimForExecution(task.id))
            val approved = engine.approveForExecution(task.id)
            assertTrue("Approval must be persisted", approved?.approvalGranted == true)
            val token = requireNotNull(
                engine.claimExecutionLease(task.id, ownerId = "workmanager-stop-test")
            ) {
                "Approved task must receive an execution lease"
            }

            assertEquals(
                JarvisWorkerInterruptionDisposition.RELEASE_LEASE,
                JarvisWorkerInterruptionPolicy.resolve(isStopped = true, offlineOnly = false)
            )
            assertTrue(engine.releaseExecutionLease(task.id, token))

            val recovered = JarvisTaskEngine(context).load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.IN_PROGRESS, recovered.status)
            assertTrue("Ordinary scheduler stops must preserve one-time owner approval", recovered.approvalGranted)
            assertEquals(0L, recovered.executionLeaseUntilMillis)
            assertEquals(null, recovered.executionLeaseToken)
        } finally {
            val editor = modePreferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
            engine.delete(task.id)
        }
    }

    @Test
    fun offlineInterruptionPausesApprovedTaskAndRevokesItsLease() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Send an email after owner approval")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertFalse(engine.claimForExecution(task.id))
            assertTrue(engine.approveForExecution(task.id)?.approvalGranted == true)
            val token = engine.claimExecutionLease(task.id, ownerId = "offline-stop-test")
            assertNotNull(token)

            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertEquals(
                JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE,
                JarvisWorkerInterruptionPolicy.resolve(isStopped = true, offlineOnly = true)
            )
            engine.pauseInProgressForOffline()

            val paused = JarvisTaskEngine(context).load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.PLANNED, paused.status)
            assertFalse("Offline-only must revoke the one-time approval", paused.approvalGranted)
            assertEquals(0L, paused.executionLeaseUntilMillis)
            assertEquals(null, paused.executionLeaseToken)
        } finally {
            val editor = modePreferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
            engine.delete(task.id)
        }
    }

}
