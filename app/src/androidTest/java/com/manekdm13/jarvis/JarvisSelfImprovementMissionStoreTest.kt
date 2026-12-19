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

    private fun seedPersistedStates(vararg missions: JarvisSelfImprovementMission) {
        val payload = org.json.JSONArray()
        missions.forEach { mission ->
            payload.put(org.json.JSONObject().apply {
                put("id", mission.id)
                put("goal", mission.goal)
                put("approvedByUser", mission.approvedByUser)
                put("createdAtMillis", mission.createdAtMillis)
                put("expiresAtMillis", mission.expiresAtMillis)
                put("maxChangedFiles", mission.maxChangedFiles)
                put("maxBuildMinutes", mission.maxBuildMinutes)
                put("maxNetworkMegabytes", mission.maxNetworkMegabytes)
                put("allowedDomains", org.json.JSONArray().apply {
                    mission.allowedDomains.forEach { put(it.name) }
                })
                put("allowedPaths", org.json.JSONArray().apply {
                    mission.allowedPaths.forEach { put(it) }
                })
                put("executionState", mission.executionState.name)
            })
        }
        val store = JarvisSelfImprovementMissionStore(context)
        val encrypt = store.javaClass.getDeclaredMethod("encrypt", String::class.java).apply {
            isAccessible = true
        }
        val ciphertext = encrypt.invoke(store, payload.toString()) as String
        preferences.edit().putString("missions_ciphertext_v1", ciphertext).commit()
    }

    @Test
    fun approvedMissionSurvivesFreshStoreInstanceAndWaitsForDedicatedHost() {
        JarvisSelfImprovementMissionStore(context).save(mission())
        val recovered = JarvisSelfImprovementMissionStore(context)
        assertEquals(mission(), recovered.loadAll().single())
        assertEquals(
            JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
            recovered.loadAll().single().executionState
        )
        assertTrue(recovered.findLegacyTermuxMissionsToPause(9_999L).isEmpty())
        assertTrue(recovered.findLegacyTermuxMissionsToPause(10_000L).isEmpty())
    }

    @Test
    fun oldEncryptedMissionWithoutRoutingStateMigratesToWaiting() {
        val legacyPayload = org.json.JSONArray().put(org.json.JSONObject().apply {
            put("id", "legacy-without-state")
            put("goal", "Improve JARVIS safely")
            put("approvedByUser", true)
            put("createdAtMillis", 100L)
            put("expiresAtMillis", 10_000L)
            put("maxChangedFiles", 40)
            put("maxBuildMinutes", 30)
            put("maxNetworkMegabytes", 512)
            put("allowedDomains", org.json.JSONArray().put("INTELLIGENCE"))
            put("allowedPaths", org.json.JSONArray().put("app/src/main"))
            // Deliberately omit executionState to simulate the pre-gate ledger.
        })
        val seedStore = JarvisSelfImprovementMissionStore(context)
        val encrypt = seedStore.javaClass.getDeclaredMethod("encrypt", String::class.java).apply {
            isAccessible = true
        }
        val ciphertext = encrypt.invoke(seedStore, legacyPayload.toString()) as String
        preferences.edit().putString("missions_ciphertext_v1", ciphertext).commit()

        val recovered = JarvisSelfImprovementMissionStore(context)
        val mission = recovered.loadAll().single()
        assertEquals(
            JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
            mission.executionState
        )
        assertTrue(recovered.findLegacyTermuxMissionsToPause(1_000L).isEmpty())
    }

    @Test
    fun genericSaveCannotSelfQualifyOrMarkAMissionAsLegacyDispatched() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission(id = "waiting"))

        listOf(
            JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED,
            JarvisSelfImprovementExecutionState.LEGACY_TERMUX_DISPATCHED
        ).forEach { state ->
            var blocked = false
            try {
                store.save(mission(id = state.name.lowercase()).copy(executionState = state))
            } catch (_: IllegalArgumentException) {
                blocked = true
            }
            assertTrue("Generic save must reject execution-state promotion to $state", blocked)
        }

        val recovered = JarvisSelfImprovementMissionStore(context)
        assertEquals(listOf("waiting"), recovered.loadAll().map { it.id })
        assertTrue(recovered.findDedicatedHostQualifiedMissions(9_999L).isEmpty())
        assertTrue(recovered.findLegacyTermuxMissionsToPause(9_999L).isEmpty())

        // Simulate records written by the separate trusted qualification flow or
        // retained from the pre-gate legacy dispatcher. Generic save cannot create them.
        seedPersistedStates(
            mission(id = "waiting"),
            mission(id = "legacy").copy(
                executionState = JarvisSelfImprovementExecutionState.LEGACY_TERMUX_DISPATCHED
            ),
            mission(id = "qualified").copy(
                executionState = JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
            )
        )
        val persisted = JarvisSelfImprovementMissionStore(context)
        assertEquals(listOf("legacy"), persisted.findLegacyTermuxMissionsToPause(9_999L).map { it.id })
        assertEquals(listOf("qualified"), persisted.findDedicatedHostQualifiedMissions(9_999L).map { it.id })
    }

    @Test
    fun revocationPersistsAndRemainsVisibleForAudit() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission())
        assertTrue(store.revoke("mission-1"))
        val recovered = JarvisSelfImprovementMissionStore(context)
        assertFalse(recovered.loadAll().single().approvedByUser)
        assertTrue(recovered.findLegacyTermuxMissionsToPause(1_000L).isEmpty())
        assertFalse(recovered.revoke("mission-1"))
    }

    @Test
    fun unapprovedMissionIsPersistedButNeverRunnable() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission(approved = false))
        assertTrue(JarvisSelfImprovementMissionStore(context).findLegacyTermuxMissionsToPause(1_000L).isEmpty())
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
