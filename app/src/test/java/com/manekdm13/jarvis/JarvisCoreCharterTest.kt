package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisCoreCharterTest {
    @Test
    fun configuredOwnerIsFaizanAndUsesStablePinnedOwnerId() {
        assertTrue(JarvisOwnerIdentity.DISPLAY_NAME == "Faizan")
        assertTrue(JarvisOwnerIdentity.OWNER_ID == "jarvis-owner-primary")
    }

    @Test
    fun ownerNameAndVoiceClaimsAreNeverTreatedAsAuthorization() {
        val policy = JarvisOwnerIdentity.AUTHORIZATION_INSTRUCTION
        assertTrue(policy.contains("spoken name"))
        assertTrue(policy.contains("voice transcript"))
        assertTrue(policy.contains("hardware-backed"))
        assertTrue(policy.contains("one-time consumption"))
        assertFalse(policy.contains("Faizan's word alone is approval"))
    }

    @Test
    fun charterDoesNotTreatEmbeddedPythonAsASecuritySandbox() {
        val charter = JarvisCoreCharter.systemInstruction()
        assertTrue(charter.contains("runs inside the app process"))
        assertTrue(charter.contains("not a sandbox"))
        assertTrue(charter.contains("user-supplied or model-generated Python"))
        assertTrue(charter.contains("not isolation from malicious in-process Python"))
    }

    @Test
    fun offlineCharterTeachesReviewAndTruthfulLearningWithoutClaimingFineTuning() {
        val charter = JarvisCoreCharter.systemInstruction()
        assertTrue(charter.contains("inspect the current source"))
        assertTrue(charter.contains("acceptance criteria"))
        assertTrue(charter.contains("independent post-change review"))
        assertTrue(charter.contains("model weights have been fine-tuned"))
        assertTrue(charter.contains("Never merge"))
    }
}
