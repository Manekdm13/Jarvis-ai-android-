package com.manekdm13.jarvis

import java.security.KeyPairGenerator
import java.security.Signature
import java.security.spec.ECGenParameterSpec
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisOwnerApprovalSignatureEncodingTest {
    @Test
    fun acceptsActualAndroidStyleP256DerSignatures() {
        val generator = KeyPairGenerator.getInstance("EC")
        generator.initialize(ECGenParameterSpec("secp256r1"))
        val pair = generator.generateKeyPair()

        repeat(32) { index ->
            val signer = Signature.getInstance("SHA256withECDSA")
            signer.initSign(pair.private)
            signer.update("jarvis-owner-approval-$index".toByteArray(Charsets.UTF_8))
            val der = signer.sign()
            val encoded = JarvisOwnerApprovalSignatureEncoding.encodeDerEcdsa(der)
            assertTrue(JarvisOwnerApprovalSignatureEncoding.isCanonicalBase64UrlDerEcdsa(encoded))
            val verifier = Signature.getInstance("SHA256withECDSA")
            verifier.initVerify(pair.public)
            val message = "jarvis-owner-approval-$index".toByteArray(Charsets.UTF_8)
            verifier.update(message)
            assertTrue("Encoded signature must remain verifiable by the host's DER verifier", verifier.verify(
                java.util.Base64.getUrlDecoder().decode(encoded)
            ))
        }
    }

    @Test
    fun rejectsRawWebCryptoSignatureAndMalformedDer() {
        val rawP1363 = ByteArray(64) { 1 }
        val malformedSequence = byteArrayOf(0x30, 0x06, 0x02, 0x01, 0x00, 0x02, 0x01, 0x01)
        val nonMinimalInteger = byteArrayOf(0x30, 0x07, 0x02, 0x02, 0x00, 0x01, 0x02, 0x01, 0x01)

        assertFalse(JarvisOwnerApprovalSignatureEncoding.isCanonicalBase64UrlDerEcdsa(
            java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(rawP1363)
        ))
        assertFalse(JarvisOwnerApprovalSignatureEncoding.isCanonicalBase64UrlDerEcdsa(
            java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(malformedSequence)
        ))
        assertFalse(JarvisOwnerApprovalSignatureEncoding.isCanonicalBase64UrlDerEcdsa(
            java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(nonMinimalInteger)
        ))
    }
}
