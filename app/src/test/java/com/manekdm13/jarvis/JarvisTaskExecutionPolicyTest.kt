package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisTaskExecutionPolicyTest {
    @Test fun researchRequiresSuccessfulRegisteredToolReceipt() {
        assertFalse(JarvisTaskExecutionPolicy.isVerifiedCompletion(
            "Research current scholarship opportunities", "task-aware-free-first", null, emptyList()
        ))
        assertTrue(JarvisTaskExecutionPolicy.isVerifiedCompletion(
            "Research current scholarship opportunities", "brain-multi-tool-mission", true,
            listOf("scholarships.discover")
        ))
    }

    @Test fun capabilityInventoryAloneIsNotExecution() {
        assertFalse(JarvisTaskExecutionPolicy.isVerifiedCompletion(
            "Find Upwork jobs matching my skills", "brain-multi-tool-mission", true,
            listOf("capabilities.assess")
        ))
        val reason = JarvisTaskExecutionPolicy.blockedReason(
            "Find Upwork jobs matching my skills", "brain-multi-tool-mission", true,
            listOf("capabilities.assess"), listOf("Freelance marketplace workflow")
        )
        assertTrue(reason.contains("not available yet"))
        assertTrue(reason.contains("not execution"))
    }

    @Test fun consequentialActionsCannotBeMarkedCompleteByBackgroundWorker() {
        listOf("Apply for this job", "Send a client message", "Accept the contract", "Install the app").forEach { goal ->
            assertTrue(JarvisTaskExecutionPolicy.requiresConsequentialAction(goal))
            assertFalse(JarvisTaskExecutionPolicy.isVerifiedCompletion(
                goal, "brain-multi-tool-mission", true, listOf("capabilities.assess")
            ))
        }
        // A URL must not turn an application or message request into a read-only task.
        assertTrue(JarvisTaskExecutionPolicy.requiresConsequentialAction(
            "Apply for this job at https://www.upwork.com/jobs/example"
        ))
    }

    @Test fun failedToolMissionCannotBeMarkedComplete() {
        assertFalse(JarvisTaskExecutionPolicy.isVerifiedCompletion(
            "Compare these two products", "brain-multi-tool-mission", false, emptyList()
        ))
    }

    @Test fun ordinaryDraftingCanCompleteWithoutExternalTool() {
        assertTrue(JarvisTaskExecutionPolicy.isVerifiedCompletion(
            "Draft a study schedule for next week", "task-aware-free-first", null, emptyList()
        ))
    }
}
