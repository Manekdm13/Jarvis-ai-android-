package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AiGatewayToolRegistryTest {
    @Test
    fun acceptsOnlyConfiguredReadOnlyWebResearch() {
        val registry = JSONObject(
            """{"version":1,"tools":[{"id":"web_research","enabled":true,"provider":"cloudflare_browser","method":"POST","endpoint":"/v1/web-agent","execution_mode":"read_only"}]}"""
        )

        assertEquals("cloudflare_browser", AiGatewayClient.validateWebResearchCapability(registry))
    }

    @Test
    fun rejectsUnavailableResearchCapability() {
        val registry = JSONObject(
            """{"version":1,"tools":[{"id":"web_research","enabled":false,"provider":null,"unavailable_reason":"No browser provider configured."}]}"""
        )

        val error = assertThrows(IllegalStateException::class.java) {
            AiGatewayClient.validateWebResearchCapability(registry)
        }
        assertEquals("No browser provider configured.", error.message)
    }

    @Test
    fun rejectsUnexpectedExecutionModeOrEndpoint() {
        val registry = JSONObject(
            """{"version":1,"tools":[{"id":"web_research","enabled":true,"provider":"tinyfish","method":"POST","endpoint":"/v1/web-agent","execution_mode":"write"}]}"""
        )

        assertThrows(IllegalArgumentException::class.java) {
            AiGatewayClient.validateWebResearchCapability(registry)
        }
    }

    @Test
    fun rejectsUnsupportedRegistryVersion() {
        assertThrows(IllegalArgumentException::class.java) {
            AiGatewayClient.validateWebResearchCapability(JSONObject("""{"version":2,"tools":[]}"""))
        }
    }
}
