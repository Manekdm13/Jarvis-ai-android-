package com.manekdm13.jarvis

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementMissionStoreTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val preferences get() = context.getSharedPreferences(
        "jarvis_self_improvement_missions", Context.MODE_PRIVATE
    )

    @After
    fun clearLedger() {
        preferences.edit().clear().commit()
    }

    private fun mission(
        id: String = "mission-1",
        approved: Boolean = true,
        expiry: Long = 10_000L
    ) = JarvisSelfImprovementMission(
        id = id,
        goal = "Improve JARVIS across the product",
        approvedByUser = approved,
        createdAtMillis = 100L,
        expiresAtMillis = expiry,
        allowedDomains = setOf(
            JarvisSelfImprovementDomain.INTELLIGENCE,
            JarvisSelfImprovementDomain.VOICE
        )
    )

    @Test
    fun approvedMissionSurvivesFreshStoreInstanceAndExpiryIsEnforced() {
        JarvisSelfImprovementMissionStore(context).save(mission())
        val recovered = JarvisSelfImprovementMissionStore(context)
        assertEquals(mission(), recovered.loadAll().single())
        assertEquals(1, recovered.findRunnable(9_999L).size)
        assertTrue(recovered.findRunnable(10_000L).isEmpty())
    }

    @Test
    fun revocationPersistsAndRemainsVisibleForAudit() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission())
        assertTrue(store.revoke("mission-1"))
        val recovered = JarvisSelfImprovementMissionStore(context)
        assertFalse(recovered.loadAll().single().approvedByUser)
        assertTrue(recovered.findRunnable(1_000L).isEmpty())
        assertFalse(recovered.revoke("mission-1"))
    }

    @Test
    fun unapprovedMissionIsPersistedButNeverRunnable() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission(approved = false))
        assertTrue(JarvisSelfImprovementMissionStore(context).findRunnable(1_000L).isEmpty())
    }

    @Test
    fun unreadableLedgerIsPreservedAndBlocksMutation() {
        val corrupt = "not-a-valid-encrypted-ledger"
        preferences.edit().putString("missions_ciphertext_v1", corrupt).commit()
        val store = JarvisSelfImprovementMissionStore(context)
        assertTrue(store.loadAll().isEmpty())
        assertTrue(store.loadError != null)
        assertEquals(corrupt, preferences.getString("missions_ciphertext_v1", null))
        var blocked = false
        try {
            store.save(mission())
        } catch (_: IllegalStateException) {
            blocked = true
        }
        assertTrue(blocked)
        assertEquals(corrupt, preferences.getString("missions_ciphertext_v1", null))
    }
}
