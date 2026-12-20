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
    fun missionIdIsImmutableAndIdenticalSaveIsRetrySafe() {
        val store = JarvisSelfImprovementMissionStore(context)
        val original = mission()
        store.save(original)
        store.save(original)
        assertEquals(original, store.loadAll().single())

        val replacements = listOf(
            original.copy(goal = "Different objective under the same ID"),
            original.copy(expiresAtMillis = 20_000L),
            original.copy(maxChangedFiles = original.maxChangedFiles - 1),
            original.copy(maxBuildMinutes = original.maxBuildMinutes - 1),
            original.copy(maxNetworkMegabytes = original.maxNetworkMegabytes - 1),
            original.copy(allowedDomains = setOf(JarvisSelfImprovementDomain.SECURITY)),
            original.copy(allowedPaths = setOf("worker/src")),
            original.copy(approvedByUser = false)
        )
        replacements.forEach { replacement ->
            var rejected = false
            try {
                store.save(replacement)
            } catch (_: IllegalArgumentException) {
                rejected = true
            }
            assertTrue("A changed mission envelope must be rejected.", rejected)
            assertEquals("A rejected replacement must preserve the original mission.", original, store.loadAll().single())
        }
    }

    @Test
    fun revokedMissionCannotBeReapprovedBySavingTheOldEnvelope() {
        val store = JarvisSelfImprovementMissionStore(context)
        val original = mission()
        store.save(original)
        assertTrue(store.revoke(original.id))

        var rejected = false
        try {
            store.save(original)
        } catch (_: IllegalArgumentException) {
            rejected = true
        }
        assertTrue("Saving an old approved envelope must not undo durable revocation.", rejected)
        assertFalse(JarvisSelfImprovementMissionStore(context).loadAll().single().approvedByUser)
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
    fun persistedHostQualifiedFlagWithoutAttestationIsDowngradedOnRecovery() {
        val selfAsserted = mission(id = "unattested-qualified").copy(
            executionState = JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
        )
        val legacyPayload = org.json.JSONArray().put(org.json.JSONObject().apply {
            put("id", selfAsserted.id)
            put("goal", selfAsserted.goal)
            put("approvedByUser", selfAsserted.approvedByUser)
            put("createdAtMillis", selfAsserted.createdAtMillis)
            put("expiresAtMillis", selfAsserted.expiresAtMillis)
            put("maxChangedFiles", selfAsserted.maxChangedFiles)
            put("maxBuildMinutes", selfAsserted.maxBuildMinutes)
            put("maxNetworkMegabytes", selfAsserted.maxNetworkMegabytes)
            put("allowedDomains", org.json.JSONArray().apply {
                selfAsserted.allowedDomains.sortedBy { it.name }.forEach { put(it.name) }
            })
            put("allowedPaths", org.json.JSONArray().apply {
                selfAsserted.allowedPaths.sorted().forEach { put(it) }
            })
            put("executionState", JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED.name)
        })
        val seedStore = JarvisSelfImprovementMissionStore(context)
        val encrypt = seedStore.javaClass.getDeclaredMethod("encrypt", String::class.java).apply {
            isAccessible = true
        }
        val ciphertext = encrypt.invoke(seedStore, legacyPayload.toString()) as String
        preferences.edit().putString("missions_ciphertext_v1", ciphertext).commit()

        val recovered = JarvisSelfImprovementMissionStore(context)
        assertEquals(
            JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
            recovered.loadAll().single().executionState
        )
        assertTrue(recovered.findDedicatedHostQualifiedMissions(1_000L).isEmpty())
    }

    @Test
    fun onlyExplicitlyLegacyDispatchedMissionsCanBePausedThroughTermux() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission(id = "waiting"))
        store.save(mission(id = "legacy").copy(
            executionState = JarvisSelfImprovementExecutionState.LEGACY_TERMUX_DISPATCHED
        ))

        val recovered = JarvisSelfImprovementMissionStore(context)
        val pauseCandidates = recovered.findLegacyTermuxMissionsToPause(9_999L)
        assertEquals(listOf("legacy"), pauseCandidates.map { it.id })
        assertTrue(recovered.findDedicatedHostQualifiedMissions(9_999L).isEmpty())
        assertEquals(
            JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST,
            store.loadAll().first { it.id == "waiting" }.executionState
        )
    }

    @Test(expected = IllegalArgumentException::class)
    fun localStoreRejectsSelfAssertedHostQualification() {
        val store = JarvisSelfImprovementMissionStore(context)
        store.save(mission(id = "qualified").copy(
            executionState = JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED
        ))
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
