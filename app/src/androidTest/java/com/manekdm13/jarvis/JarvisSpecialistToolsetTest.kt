package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSpecialistToolsetTest {
    @Test
    fun researchExecutesThroughRegisteredBrowserToolAndReturnsProvenance() {
        var calls = 0
        var requestedUrl = ""
        var requestedGoal = ""
        val tools = JarvisSpecialistToolset(browserResearch = { gateway, url, goal ->
            assertEquals("https://gateway.example.workers.dev", gateway)
            calls++
            requestedUrl = url
            requestedGoal = goal
            "Finding: official source confirms the policy. Source: https://example.org/policy"
        })
        try {
            val result = tools.research(
                "https://gateway.example.workers.dev",
                "Find the latest official food safety guidance"
            )
            assertTrue(result.error.orEmpty(), result.ok)
            assertEquals(1, calls)
            assertTrue(requestedUrl.startsWith("https://www.google.com/search?q="))
            assertTrue(requestedGoal.contains("latest official food safety guidance"))
            assertEquals(
                "Finding: official source confirms the policy. Source: https://example.org/policy",
                result.output?.optString("research")
            )
            assertNotNull(result.provenance)
            assertEquals("browser.research", result.provenance?.toolId)
            assertTrue(result.provenance?.source.orEmpty().startsWith("https://www.google.com/search"))
        } finally {
            tools.close()
        }
    }

    @Test
    fun repeatedResearchRequestUsesRegistryIdempotencyCache() {
        var calls = 0
        val tools = JarvisSpecialistToolset(browserResearch = { _, _, _ ->
            calls++
            "Evidence from source."
        })
        try {
            val first = tools.research("https://gateway.example.workers.dev", "same query", 10_000L)
            val second = tools.research("https://gateway.example.workers.dev", "same query", 10_001L)
            assertTrue(first.ok)
            assertTrue(second.ok)
            assertEquals(1, calls)
            assertEquals(true, second.provenance?.cached)
        } finally {
            tools.close()
        }
    }

    @Test
    fun emptyBrowserEvidenceFailsClosed() {
        val tools = JarvisSpecialistToolset(browserResearch = { _, _, _ -> "" })
        try {
            val result = tools.research("https://gateway.example.workers.dev", "verify this claim")
            assertFalse(result.ok)
            assertTrue(result.error.orEmpty().contains("no research evidence"))
        } finally {
            tools.close()
        }
    }
}
