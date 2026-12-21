package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import java.util.UUID

class JarvisGatewayUrlSettingsTest {
    private fun newPreferences() = InstrumentationRegistry.getInstrumentation()
        .targetContext
        .getSharedPreferences("jarvis_gateway_url_test_" + UUID.randomUUID(), 0)

    @Test
    fun migratesOnlyTheExactLegacyGatewayDefaultToTheReleaseOrigin() {
        val preferences = newPreferences()
        preferences.edit()
            .putString("ai_gateway_url", "https://jarvis-ai-gateway.juttfaizan794.workers.dev")
            .commit()

        val result = JarvisGatewayUrlSettings.resolve(
            preferences,
            "https://api.jarvis.example"
        )

        assertEquals("https://api.jarvis.example", result)
        assertEquals("https://api.jarvis.example", preferences.getString("ai_gateway_url", null))
    }

    @Test
    fun preservesAnOwnerConfiguredCustomGatewayUrl() {
        val preferences = newPreferences()
        preferences.edit().putString("ai_gateway_url", "https://owner-managed.example.net").commit()

        val result = JarvisGatewayUrlSettings.resolve(
            preferences,
            "https://api.jarvis.example"
        )

        assertEquals("https://owner-managed.example.net", result)
        assertEquals("https://owner-managed.example.net", preferences.getString("ai_gateway_url", null))
    }

    @Test
    fun usesTheReleaseOriginWhenNoGatewayWasSaved() {
        val preferences = newPreferences()

        assertEquals(
            "https://api.jarvis.example",
            JarvisGatewayUrlSettings.resolve(preferences, "https://api.jarvis.example")
        )
        assertNull(preferences.getString("ai_gateway_url", null))
    }

    @Test
    fun ignoresInvalidSavedUrlsWithoutPersistingThemAsTheDefault() {
        val preferences = newPreferences()
        preferences.edit().putString("ai_gateway_url", "http://insecure.example").commit()

        assertEquals(
            "https://api.jarvis.example",
            JarvisGatewayUrlSettings.resolve(preferences, "https://api.jarvis.example")
        )
        assertEquals("http://insecure.example", preferences.getString("ai_gateway_url", null))
    }
}
