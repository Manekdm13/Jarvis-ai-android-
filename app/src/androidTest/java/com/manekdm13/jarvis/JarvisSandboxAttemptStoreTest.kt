package com.manekdm13.jarvis

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisSandboxAttemptStoreTest {
    private lateinit var context: Context
    private lateinit var store: JarvisSandboxAttemptStore

    @Before
    fun setUp() {
        context = InstrumentationRegistry.getInstrumentation().targetContext
        context.getSharedPreferences("jarvis_sandbox_attempt_ledger", Context.MODE_PRIVATE)
            .edit().clear().commit()
        context.deleteSharedPreferences("jarvis_sandbox_attempt_ledger")
        store = JarvisSandboxAttemptStore(context)
    }

    @Test
    fun createAndReloadAttemptPersistsEncryptedSnapshot() {
        val initial = JarvisSandboxAttemptState.newAttempt("persist-1")
        assertTrue(store.create(initial))
        val reloaded = JarvisSandboxAttemptStore(context).load("persist-1")
        assertNotNull(reloaded)
        assertEquals(initial.attemptId, reloaded?.attemptId)
        assertEquals(initial.phase, reloaded?.phase)
        assertEquals(0L, reloaded?.revision)

        val raw = context.getSharedPreferences("jarvis_sandbox_attempt_ledger", Context.MODE_PRIVATE)
            .getString("attempt_v1_persist-1", null)
        assertNotNull(raw)
        assertFalse(raw!!.contains("persist-1"))
        assertFalse(raw.contains("CREATED"))
    }

    @Test
    fun compareAndSwapRejectsStaleSupervisorRevision() {
        val initial = JarvisSandboxAttemptState.newAttempt("cas-1")
        assertTrue(store.create(initial))
        val authorized = initial.reduce(
            JarvisSandboxAttemptState.Event.Authorize(true, "approval-digest", 1L, 100L)
        )
        assertTrue(store.update("cas-1", expectedRevision = 0L, next = authorized))
        assertFalse(store.update("cas-1", expectedRevision = 0L, next = authorized))
        assertEquals(1L, store.load("cas-1")?.revision)
    }

    @Test
    fun ledgerRejectsDuplicateAttemptCreation() {
        assertTrue(store.create(JarvisSandboxAttemptState.newAttempt("duplicate-1")))
        try {
            store.create(JarvisSandboxAttemptState.newAttempt("duplicate-1"))
            throw AssertionError("Duplicate attempt creation should fail.")
        } catch (_: IllegalArgumentException) {
            assertEquals(0L, store.load("duplicate-1")?.revision)
        }
    }

    @Test
    fun missingAttemptIsNotCreatedByRead() {
        assertNull(store.load("does-not-exist"))
        assertTrue(store.loadAll().isEmpty())
    }
}
