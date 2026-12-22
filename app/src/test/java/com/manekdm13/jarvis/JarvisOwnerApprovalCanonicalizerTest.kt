package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertThrows
import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisOwnerApprovalCanonicalizerTest {
    @Test
    fun canonicalJsonSortsObjectKeysAndPreservesArrayOrder() {
        val value = mapOf(
            "z" to listOf(2, 1),
            "a" to mapOf("y" to true, "x" to "JARVIS")
        )
        assertEquals(
            """{"a":{"x":"JARVIS","y":true},"z":[2,1]}""",
            JarvisOwnerApprovalCanonicalizer.canonical(value)
        )
    }

    @Test
    fun approvalSignatureBytesExcludeOnlyTheDetachedSignature() {
        val approval = mapOf(
            "mission_id" to "mission-1",
            "signature" to "not-part-of-signed-bytes",
            "task_id" to "task-1"
        )
        assertEquals(
            """{"mission_id":"mission-1","task_id":"task-1"}""",
            String(JarvisOwnerApprovalCanonicalizer.approvalBytes(approval), Charsets.UTF_8)
        )
    }

    @Test
    fun canonicalJsonUsesPythonCompatibleControlAndUnicodeEscaping() {
        val value = mapOf("text" to "café\nline\t1")
        assertEquals(
            """{"text":"café\nline\t1"}""",
            JarvisOwnerApprovalCanonicalizer.canonical(value)
        )
    }

    @Test
    fun ownerApprovalSignatureOperationSignsBytesAfterAuthenticationCallback() {
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"))
        val keyPair = generator.generateKeyPair()
        val bytes = """{"mission_id":"mission-1","task_id":"task-1"}""".toByteArray(Charsets.UTF_8)

        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(keyPair.private)
        val signed = JarvisOwnerApprovalSignatureOperation.signAfterAuthentication(signer, bytes)

        val verifier = Signature.getInstance("SHA256withECDSA")
        verifier.initVerify(keyPair.public)
        verifier.update(bytes)
        assertTrue(verifier.verify(signed))
    }

    @Test
    fun canonicalJsonRejectsFractionalAndUnsafeNumbers() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalCanonicalizer.canonical(mapOf("fraction" to 1.5))
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalCanonicalizer.canonical(mapOf("unsafe" to 9_007_199_254_740_992L))
        }
    }
}
