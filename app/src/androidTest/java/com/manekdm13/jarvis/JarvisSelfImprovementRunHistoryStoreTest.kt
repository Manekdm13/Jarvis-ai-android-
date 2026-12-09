package com.manekdm13.jarvis

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementRunHistoryStoreTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val preferences get() = context.getSharedPreferences(
        "jarvis_self_improvement_history", Context.MODE_PRIVATE
    )

    @After
    fun clearLedger() {
        preferences.edit().clear().commit()
    }

    private fun event(
        id: String,
        missionId: String = "mission-1",
        state: JarvisImprovementState = JarvisImprovementState.IMPLEMENTING
    ) = JarvisImprovementEvent(
        id = id,
        missionId = missionId,
        findingId = "finding-1",
        state = state,
        detail = "Recorded $state",
        createdAtMillis = 100L,
        iteration = 0
    )

    @Test
    fun eventsSurviveFreshStoreAndCanBeFilteredByMission() {
        val store = JarvisSelfImprovementRunHistoryStore(context)
        store.append(event("event-1"))
        store.append(event("event-2", state = JarvisImprovementState.VALIDATING))
        store.append(event("event-3", missionId = "mission-2"))

        val recovered = JarvisSelfImprovementRunHistoryStore(context)
        assertEquals(listOf("event-1", "event-2", "event-3"), recovered.loadAll().map { it.id })
        assertEquals(listOf("event-1", "event-2"), recovered.eventsForMission("mission-1").map { it.id })
    }

    @Test
    fun duplicateEventIdsAreRejectedWithoutChangingHistory() {
        val store = JarvisSelfImprovementRunHistoryStore(context)
        store.append(event("same-id"))
        assertThrows(IllegalArgumentException::class.java) { store.append(event("same-id")) }
        assertEquals(listOf("same-id"), store.loadAll().map { it.id })
    }

    @Test
    fun corruptHistoryIsPreservedAndBlocksWrites() {
        val corrupt = "not-an-encrypted-ledger"
        preferences.edit().putString("history_ciphertext_v1", corrupt).commit()
        val store = JarvisSelfImprovementRunHistoryStore(context)
        assertTrue(store.loadAll().isEmpty())
        assertTrue(store.loadError != null)
        assertThrows(IllegalStateException::class.java) { store.append(event("new-event")) }
        assertEquals(corrupt, preferences.getString("history_ciphertext_v1", null))
    }
}
