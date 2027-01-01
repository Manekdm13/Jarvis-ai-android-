package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.After
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

/**
 * Verifies durable task-state behavior across fresh engine instances.
 * This is ledger persistence coverage, not a claim that Android process death
 * or reboot was physically induced by this test.
 */
class JarvisTaskLedgerRecoveryTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val preferencesName = "jarvis_task_ledger_test_" + UUID.randomUUID()
    private val keyAlias = "jarvis_task_ledger_test_" + UUID.randomUUID().toString().replace("-", "")

    private fun engine() = JarvisTaskEngine(context, preferencesName, keyAlias)

    @After
    fun cleanIsolatedLedger() {
        context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
            .edit().clear().commit()
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
    }

    @Test
    fun startupRecoveryRefusesUnreadableLedgerAndPreservesOriginalData() {
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        val malformed = "[{}]"
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", malformed).commit()
            val engine = engine()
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
    fun wrongEncryptedPreferenceTypeIsReportedAndCannotBeOverwritten() {
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        val original = preferences.all["tasks_ciphertext_v2"]
        try {
            assertTrue(preferences.edit().putInt("tasks_ciphertext_v2", 17).commit())
            val engine = engine()
            assertTrue(engine.load().isEmpty())
            assertNotNull("Wrong preference type must be diagnosed", engine.loadError)
            var blocked = false
            try {
                engine.create("Must not overwrite malformed typed data")
            } catch (_: IllegalStateException) {
                blocked = true
            }
            assertTrue("Mutations must fail closed for malformed preference types", blocked)
            assertEquals(17, preferences.all["tasks_ciphertext_v2"])
        } finally {
            val editor = preferences.edit()
            when (original) {
                null -> editor.remove("tasks_ciphertext_v2")
                is String -> editor.putString("tasks_ciphertext_v2", original)
                is Int -> editor.putInt("tasks_ciphertext_v2", original)
                is Long -> editor.putLong("tasks_ciphertext_v2", original)
                is Boolean -> editor.putBoolean("tasks_ciphertext_v2", original)
                is Float -> editor.putFloat("tasks_ciphertext_v2", original)
                is Set<*> -> editor.putStringSet("tasks_ciphertext_v2", original.filterIsInstance<String>().toSet())
            }
            editor.commit()
        }
    }

    @Test
    fun emptyEncryptedPreferenceIsNotTreatedAsMissingAndCannotBeOverwritten() {
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        assertTrue(preferences.edit().putString("tasks_ciphertext_v2", "").commit())

        val damagedEngine = engine()
        assertTrue(damagedEngine.load().isEmpty())
        assertNotNull("An empty encrypted value is malformed, not an absent ledger", damagedEngine.loadError)

        var blocked = false
        try {
            damagedEngine.create("Must not overwrite empty malformed ciphertext")
        } catch (_: IllegalStateException) {
            blocked = true
        }
        assertTrue("Mutations must fail closed for empty encrypted data", blocked)
        assertEquals("", preferences.getString("tasks_ciphertext_v2", null))
    }

    @Test
    fun inProgressTaskCanBeRecoveredFromEncryptedLedgerByFreshEngine() {
        val engine = engine()
        val task = engine.create("Research recovery test ${System.currentTimeMillis()}")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertTrue("First worker claim should succeed", engine.claimForExecution(task.id))

            // Constructing a new engine forces a reload from persisted encrypted preferences.
            val recoveredEngine = engine()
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
        val engine = engine()
        val task = engine.create("Send an email recovery approval test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertFalse("Sensitive task must not run without approval",
                engine.claimForExecution(task.id))

            val afterCheckpoint = engine()
            assertEquals(JarvisTaskStatus.WAITING_FOR_APPROVAL,
                afterCheckpoint.load().first { it.id == task.id }.status)
            assertNotNull(afterCheckpoint.approveForExecution(task.id))

            val recoveredApproved = engine()
            assertTrue("Persisted one-time approval should permit resumed task",
                recoveredApproved.claimForExecution(task.id))
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun expiredWorkerCannotFinishOrReleaseNewerWorkersLease() {
        val engine = engine()
        val task = engine.create("Lease fencing stale worker test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            val firstToken = engine.claimExecutionLease(task.id, 1_000_000L)
            assertNotNull("First worker must receive a lease token", firstToken)

            val secondToken = engine.claimExecutionLease(task.id, 1_000_000L + 31 * 60 * 1_000L)
            assertNotNull("A worker must be able to reclaim an expired lease", secondToken)
            assertFalse("Old worker cannot release the newer lease",
                engine.releaseExecutionLease(task.id, firstToken))
            assertFalse("Old worker cannot commit a result after lease expiry",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "stale", firstToken))
            assertTrue("Current worker can commit using its own lease",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "fresh", secondToken))
            val saved = engine().load().first { it.id == task.id }
            assertEquals(JarvisTaskStatus.COMPLETED, saved.status)
            assertEquals("fresh", saved.notes)
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun cancellationCannotBeOverwrittenByLateWorkerCompletion() {
        val engine = engine()
        val task = engine.create("Cancellation race recovery test")
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            assertTrue(engine.claimForExecution(task.id))
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.CANCELLED))
            assertFalse("Late completion must not overwrite cancellation",
                engine.finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "late result"))
            assertEquals(JarvisTaskStatus.CANCELLED,
                engine().load().first { it.id == task.id }.status)
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun concurrentEngineInstancesCannotClaimTheSameTask() {
        val engine = engine()
        val task = engine.create("Concurrent lease claim test")
        val start = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(2)
        try {
            assertNotNull(engine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS))
            val first = pool.submit<Boolean> {
                start.await()
                engine().claimForExecution(task.id)
            }
            val second = pool.submit<Boolean> {
                start.await()
                engine().claimForExecution(task.id)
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
        val setup = engine()
        val gate = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(6)
        val createdIds = java.util.Collections.synchronizedList(mutableListOf<String>())
        try {
            val futures = (1..6).map { index ->
                pool.submit {
                    gate.await()
                    val created = engine().create("Concurrent creation $index")
                    createdIds += created.id
                }
            }
            gate.countDown()
            futures.forEach { it.get(10, java.util.concurrent.TimeUnit.SECONDS) }
            val persistedIds = engine().load().map { it.id }.toSet()
            assertEquals("Every concurrent creation must remain persisted", 6, createdIds.size)
            assertTrue("No task creation may be lost", persistedIds.containsAll(createdIds))
        } finally {
            createdIds.forEach { setup.delete(it) }
            pool.shutdownNow()
        }
    }

    @Test
    fun concurrentCancellationAndCompletionCannotOverwriteTerminalState() {
        val setup = engine()
        val task = setup.create("Concurrent terminal transition test")
        val gate = java.util.concurrent.CountDownLatch(1)
        val pool = java.util.concurrent.Executors.newFixedThreadPool(2)
        try {
            setup.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
            val completion = pool.submit<Boolean> {
                gate.await()
                engine().finishIfInProgress(task.id, JarvisTaskStatus.COMPLETED, "done")
            }
            val cancellation = pool.submit<JarvisTask?> {
                gate.await()
                engine().updateStatus(task.id, JarvisTaskStatus.CANCELLED, "cancelled")
            }
            gate.countDown()
            val completed = completion.get(10, java.util.concurrent.TimeUnit.SECONDS)
            val cancelled = cancellation.get(10, java.util.concurrent.TimeUnit.SECONDS)
            val finalStatus = engine().load().first { it.id == task.id }.status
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
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        val original = preferences.getString("tasks_ciphertext_v2", null)
        val corruptValue = "not-a-valid-encrypted-ledger"
        try {
            assertTrue(preferences.edit().putString("tasks_ciphertext_v2", corruptValue).commit())
            val damagedEngine = engine()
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
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        val malformedButValidJson = "[{}]"
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", malformedButValidJson).commit()
            val engine = engine()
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
        val preferences = context.getSharedPreferences(preferencesName, android.content.Context.MODE_PRIVATE)
        val encryptedOriginal = preferences.getString("tasks_ciphertext_v2", null)
        val legacyOriginal = preferences.getString("tasks_v1", null)
        try {
            preferences.edit().remove("tasks_ciphertext_v2").putString("tasks_v1", "{broken-json").commit()
            val engine = engine()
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
}
