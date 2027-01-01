package com.manekdm13.jarvis

import android.content.Context
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.After
import org.junit.Test
import java.util.UUID

class AiNetworkPolicyTest {
    private val context = InstrumentationRegistry.getInstrumentation().targetContext
    private val preferencesName = "jarvis_ai_policy_test_" + UUID.randomUUID()
    private val preferences
        get() = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)

    @After
    fun cleanPreferences() {
        preferences.edit().clear().commit()
    }

    @Test
    fun missingModePreservesLegacyAutoDefault() {
        assertNull(AiNetworkPolicy.readMode(preferences))
        assertTrue(AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(preferences)))
        assertTrue(AiNetworkPolicy.isLocalAiAllowed(AiNetworkPolicy.readMode(preferences)))
    }

    @Test
    fun knownModesAreReadWithoutChangingTheirMeaning() {
        assertTrue(preferences.edit().putString("ai_mode", "OFFLINE_ONLY").commit())
        assertEquals("OFFLINE_ONLY", AiNetworkPolicy.readMode(preferences))
        assertFalse(AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(preferences)))
        assertTrue(AiNetworkPolicy.isLocalAiAllowed(AiNetworkPolicy.readMode(preferences)))
    }

    @Test
    fun malformedStoredTypeFailsClosedForBothNetworkAndLocalInference() {
        assertTrue(preferences.edit().putInt("ai_mode", 7).commit())
        val mode = AiNetworkPolicy.readMode(preferences)
        assertEquals("INVALID", mode)
        assertFalse(AiNetworkPolicy.isOnlineAiAllowed(mode))
        assertFalse(AiNetworkPolicy.isLocalAiAllowed(mode))
    }
}
