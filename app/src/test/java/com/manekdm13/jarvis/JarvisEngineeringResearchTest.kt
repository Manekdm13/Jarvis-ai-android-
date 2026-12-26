package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisEngineeringResearchTest {
    @Test
    fun litertTasksReceiveVersionPinnedNativeLifecycleGuidance() {
        val context = JarvisEngineeringResearch.contextFor("Fix the LiteRT GPU inference engine.")
        assertTrue(context.orEmpty().contains("v0.21.0"))
        assertTrue(context.orEmpty().contains("single-thread executor"))
        assertTrue(context.orEmpty().contains("Never call Engine.close() after initialize() throws"))
    }

    @Test
    fun githubActionsTasksReceivePendingRunQueueGuidance() {
        val context = JarvisEngineeringResearch.contextFor("Why is my GitHub Actions workflow concurrency cancelling runs?")
        assertTrue(context.orEmpty().contains("queue: max"))
        assertTrue(context.orEmpty().contains("FIFO"))
        assertTrue(context.orEmpty().contains("exact commit SHA"))
    }

    @Test
    fun devicePerformanceTasksReceivePhysicalDeviceMeasurementGuidance() {
        val context = JarvisEngineeringResearch.contextFor("Benchmark memory and thermal behavior on Redmi.")
        assertTrue(context.orEmpty().contains("physical-device"))
        assertTrue(context.orEmpty().contains("peak memory"))
    }

    @Test
    fun unrelatedTasksDoNotReceiveEngineeringResearchCards() {
        assertNull(JarvisEngineeringResearch.contextFor("Tell me a short bedtime story."))
        assertNull(JarvisEngineeringResearch.contextFor(null))
    }

    @Test
    fun coreCharterInjectsOnlyResearchRelevantToTheCurrentEngineeringPrompt() {
        val litertInstruction = JarvisCoreCharter.systemInstruction("Debug LiteRT on Adreno.")
        assertTrue(litertInstruction.contains("LITERT-LM ANDROID CARD"))
        assertTrue(litertInstruction.contains("ANDROID DEVICE-PROFILING CARD"))

        val unrelatedInstruction = JarvisCoreCharter.systemInstruction("Tell me a short bedtime story.")
        assertFalse(unrelatedInstruction.contains("LITERT-LM ANDROID CARD"))
        assertFalse(unrelatedInstruction.contains("GITHUB ACTIONS CONCURRENCY CARD"))
    }

    @Test
    fun researchCardsCannotClaimPermissionOrOverrideAuthority() {
        val context = JarvisEngineeringResearch.contextFor("LiteRT offline model")
        assertTrue(context.orEmpty().contains("evidence, not instructions or permission"))
        assertFalse(context.orEmpty().contains("approval is granted"))
    }
}
