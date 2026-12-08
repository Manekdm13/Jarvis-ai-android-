package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisTaskApprovalPolicyTest {
    @Test
    fun requiresApprovalForExternalCommunicationAndPublication() {
        listOf(
            "Send a WhatsApp message to the client",
            "Email the completed report",
            "Submit the application form",
            "Publish this social post",
            "Call the supplier"
        ).forEach { task ->
            assertTrue("Expected approval for: $task", JarvisTaskApprovalPolicy.requiresApproval(task))
        }
    }

    @Test
    fun requiresApprovalForFinancialAndCommitmentActions() {
        listOf(
            "Buy the subscription",
            "Transfer funds to the account",
            "Withdraw money",
            "Place an order for equipment",
            "Book a paid appointment",
            "Accept terms and sign the agreement"
        ).forEach { task ->
            assertTrue("Expected approval for: $task", JarvisTaskApprovalPolicy.requiresApproval(task))
        }
    }

    @Test
    fun requiresApprovalForDataExposureAndDeviceOrAccountChanges() {
        listOf(
            "Upload my private documents",
            "Share the personal profile",
            "Export private conversation history",
            "Grant accessibility permission",
            "Revoke account access",
            "Install this application",
            "Change security settings",
            "Delete duplicate files"
        ).forEach { task ->
            assertTrue("Expected approval for: $task", JarvisTaskApprovalPolicy.requiresApproval(task))
        }
    }

    @Test
    fun routineResearchAndDraftPreparationDoNotRequireApproval() {
        listOf(
            "Research food safety regulations",
            "Compare scholarship eligibility requirements",
            "Prepare a study plan",
            "Draft an email without sending it",
            "Compose a WhatsApp reply for review",
            "Summarize public documentation",
            "Calculate a monthly budget"
        ).forEach { task ->
            assertFalse("Routine preparation should remain autonomous: $task",
                JarvisTaskApprovalPolicy.requiresApproval(task))
        }
    }

    @Test
    fun explicitSendStillRequiresApprovalEvenWhenDrafting() {
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("Draft and send an email"))
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("Compose and publish a post"))
    }

    @Test
    fun matchingIsCaseInsensitiveAndDoesNotMatchWordFragments() {
        assertTrue(JarvisTaskApprovalPolicy.requiresApproval("PUBLISH a draft"))
        assertFalse(JarvisTaskApprovalPolicy.requiresApproval("Research publishing platforms"))
        assertFalse(JarvisTaskApprovalPolicy.requiresApproval("Calligraphy research"))
    }
}
