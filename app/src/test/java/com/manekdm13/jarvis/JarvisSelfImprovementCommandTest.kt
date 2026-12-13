package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementCommandTest {
    @Test
    fun acceptsDirectTypedAndSpokenImprovementInstructions() {
        listOf(
            "improve",
            "Jarvis improve",
            "Jarvis, improve",
            "Jarvis, improve yourself",
            "improve yourself",
            "Please upgrade yourself",
            "Always be improving",
            "Keep improving yourself",
            "Continue improving",
            "Never stop improving yourself",
            "Become better and better",
            "Keep getting better",
            "Jarvis make yourself more capable",
            "Jarvis, improve your reasoning",
            "Find your weaknesses and fix them",
            "Self-improve",
            "Jarvis improve food science",
            "Jarvis, improve on voice recognition",
            "Improve your memory retrieval"
        ).forEach { assertTrue("Expected direct approval: $it", JarvisSelfImprovementCommand.isDirectApproval(it)) }
    }

    @Test
    fun doesNotTreatQuestionsOrInstructionsAboutTheUserAsApproval() {
        listOf(
            "How can I improve myself?",
            "How can Jarvis improve itself?",
            "What does self-improvement mean?",
            "Improve my CV",
            "Research ways to improve AI systems"
        ).forEach { assertFalse("Must not grant approval: $it", JarvisSelfImprovementCommand.isDirectApproval(it)) }
    }

    @Test
    fun extractsTopicWithoutTreatingUserTasksAsJarvisApproval() {
        assertEquals("food science", JarvisSelfImprovementCommand.targetTopic("Jarvis improve food science"))
        assertEquals("voice recognition", JarvisSelfImprovementCommand.targetTopic("Jarvis, improve on voice recognition"))
        assertEquals("memory retrieval", JarvisSelfImprovementCommand.targetTopic("Improve your memory retrieval"))
        assertEquals(null, JarvisSelfImprovementCommand.targetTopic("Improve my CV"))
        assertEquals(null, JarvisSelfImprovementCommand.targetTopic("Jarvis, improve yourself"))
        assertEquals(null, JarvisSelfImprovementCommand.targetTopic("Jarvis, improve yourself and become more capable"))
        assertEquals(null, JarvisSelfImprovementCommand.targetTopic("Improve your own system"))
    }

    @Test
    fun createsBroadMissionBoundToTheExactInstructionAndBoundedLifetime() {
        val mission = JarvisSelfImprovementCommand.createApprovedMission(
            "Jarvis, improve yourself and become more capable",
            nowMillis = 10_000L
        )
        assertTrue(mission.approvedByUser)
        assertTrue(mission.goal.contains("highest-impact evidence-backed improvement"))
        assertEquals(10_000L, mission.createdAtMillis)
        assertEquals(10_000L + JarvisSelfImprovementCommand.DEFAULT_MISSION_LIFETIME_MILLIS, mission.expiresAtMillis)
        assertEquals(JarvisSelfImprovementDomain.entries.toSet(), mission.allowedDomains)
    }

    @Test
    fun topicDirectedMissionUsesTheRequestedCapabilityAsItsGoal() {
        val mission = JarvisSelfImprovementCommand.createApprovedMission("Jarvis, improve on food science")
        assertEquals("Improve this JARVIS capability immediately: food science", mission.goal)
    }

    @Test
    fun capabilityAcquisitionMissionIsBoundToTheUserGoalAndInternalOnly() {
        val mission = JarvisSelfImprovementCommand.createCapabilityAcquisitionMission(
            "Install Upwork, create an account and find clients",
            nowMillis = 20_000L
        )
        assertTrue(mission.approvedByUser)
        assertTrue(mission.goal.contains("Install Upwork, create an account and find clients"))
        assertTrue(mission.goal.contains("Implement internal integrations only"))
        assertEquals(20_000L, mission.createdAtMillis)
        assertEquals(20_000L + JarvisSelfImprovementCommand.DEFAULT_MISSION_LIFETIME_MILLIS, mission.expiresAtMillis)
        assertEquals(JarvisSelfImprovementDomain.entries.toSet(), mission.allowedDomains)
    }

    @Test(expected = IllegalArgumentException::class)
    fun refusesAnEmptyCapabilityAcquisitionGoal() {
        JarvisSelfImprovementCommand.createCapabilityAcquisitionMission(" ")
    }

    @Test(expected = IllegalArgumentException::class)
    fun refusesAnOversizedCapabilityAcquisitionGoal() {
        JarvisSelfImprovementCommand.createCapabilityAcquisitionMission("x".repeat(501))
    }

    @Test(expected = IllegalArgumentException::class)
    fun refusesToCreateMissionFromNonApprovalText() {
        JarvisSelfImprovementCommand.createApprovedMission("How can I improve myself?")
    }

    @Test(expected = IllegalArgumentException::class)
    fun refusesUnboundedMissionLifetime() {
        JarvisSelfImprovementCommand.createApprovedMission(
            "Jarvis, improve yourself",
            nowMillis = 1L,
            lifetimeMillis = JarvisSelfImprovementCommand.MAX_MISSION_LIFETIME_MILLIS + 1L
        )
    }

    private fun assertEquals(expected: Any?, actual: Any?) =
        org.junit.Assert.assertEquals(expected, actual)
}
