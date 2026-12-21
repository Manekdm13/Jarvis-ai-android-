package com.manekdm13.jarvis

import android.content.Context
import android.util.Base64
import androidx.test.core.app.ApplicationProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.security.KeyStore
import java.security.MessageDigest
import java.security.Signature
import java.util.UUID

@RunWith(AndroidJUnit4::class)
class JarvisDevicePairingClientTest {
    @Test
    fun dedicatedHostIdentityIsPreferredForGatewayAndOwnerApprovalBinding() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val legacyDeviceId = "legacy-termux-" + UUID.randomUUID().toString()
        val hostId = "dedicated-host-" + UUID.randomUUID().toString()
        val preferences = JarvisEncryptedPreferences(
            context,
            "jarvis_device_pairing",
            "jarvis_device_pairing_storage_v1"
        )
        val legacyAlias = "jarvis_dispatch_" + sha256(legacyDeviceId).take(20)
        val hostAlias = "jarvis_dispatch_" + sha256(hostId).take(20)
        try {
            assertTrue(preferences.putStrings(mapOf(
                "paired_termux_device_id" to legacyDeviceId,
                "paired_dedicated_host_device_id" to hostId,
            )))

            val client = JarvisDevicePairingClient(context)
            assertEquals(
                "The owner-action envelope must bind to the same enrolled device identity used on its gateway request.",
                hostId,
                client.requirePairedDeviceId()
            )
            val headers = client.signGatewayRequest("POST", "/v1/owner/actions/execute", "{}")
            assertEquals(hostId, headers["X-Jarvis-Device-Id"])

            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val certificate = requireNotNull(store.getCertificate(hostAlias))
            val canonical = listOf(
                headers["X-Jarvis-Timestamp"] ?: error("timestamp missing"),
                headers["X-Jarvis-Nonce"] ?: error("nonce missing"),
                "POST",
                "/v1/owner/actions/execute",
                sha256("{}")
            ).joinToString(".")
            val verifier = Signature.getInstance("SHA256withECDSA")
            verifier.initVerify(certificate.publicKey)
            verifier.update(canonical.toByteArray(Charsets.UTF_8))
            assertTrue(
                "Gateway authentication must use the dedicated-host app key, not the legacy Termux key.",
                verifier.verify(Base64.decode(
                    headers["X-Jarvis-Signature"],
                    Base64.URL_SAFE or Base64.NO_WRAP
                ))
            )
        } finally {
            preferences.putStrings(mapOf(
                "paired_termux_device_id" to "",
                "paired_dedicated_host_device_id" to "",
            ))
            runCatching {
                KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(legacyAlias)
                KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(hostAlias)
            }
        }
    }

    @Test
    fun gatewayRequestUsesNonExportableKeystoreKeyAndExactCanonicalPayload() {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val deviceId = "android-pairing-test-" + UUID.randomUUID().toString()
        val preferences = context.getSharedPreferences("jarvis_device_pairing", Context.MODE_PRIVATE)
        val keyAlias = "jarvis_dispatch_" + sha256(deviceId).take(20)
        try {
            val encrypted = JarvisEncryptedPreferences(
                context,
                "jarvis_device_pairing",
                "jarvis_device_pairing_storage_v1"
            )
            assertTrue(encrypted.putStrings(mapOf("paired_termux_device_id" to deviceId)))

            val client = JarvisDevicePairingClient(context)
            val body = """{"message":"bounded test","history":"fixture"}"""
            val headers = client.signGatewayRequest("POST", "/v1/chat", body)
            assertEquals(deviceId, headers["X-Jarvis-Device-Id"])
            val timestamp = headers["X-Jarvis-Timestamp"] ?: error("timestamp missing")
            val nonce = headers["X-Jarvis-Nonce"] ?: error("nonce missing")
            val encodedSignature = headers["X-Jarvis-Signature"] ?: error("signature missing")
            assertTrue(timestamp.toLong() in (System.currentTimeMillis() - 60_000)..(System.currentTimeMillis() + 60_000))
            assertTrue(nonce.length >= 24)

            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            val certificate = store.getCertificate(keyAlias)
            assertNotNull("P-256 public key must be present in Android Keystore", certificate)
            val privateKey = store.getKey(keyAlias, null)
            assertNotNull(privateKey)
            assertNull("Android Keystore private key must not be exportable", (privateKey as java.security.PrivateKey).encoded)

            val canonical = listOf(timestamp, nonce, "POST", "/v1/chat", sha256(body)).joinToString(".")
            val verifier = Signature.getInstance("SHA256withECDSA")
            verifier.initVerify(certificate.publicKey)
            verifier.update(canonical.toByteArray(Charsets.UTF_8))
            assertTrue(
                "Worker canonical request signature must verify with the enrolled public key",
                verifier.verify(Base64.decode(encodedSignature, Base64.URL_SAFE or Base64.NO_WRAP))
            )

            val tamperedVerifier = Signature.getInstance("SHA256withECDSA")
            tamperedVerifier.initVerify(certificate.publicKey)
            tamperedVerifier.update(
                listOf(timestamp, nonce, "POST", "/v1/chat", sha256(body + "tampered")).joinToString(".")
                    .toByteArray(Charsets.UTF_8)
            )
            assertFalse("A body change must invalidate the signature", tamperedVerifier.verify(
                Base64.decode(encodedSignature, Base64.URL_SAFE or Base64.NO_WRAP)
            ))

            val second = client.signGatewayRequest("POST", "/v1/chat", body)
            assertNotEquals("Every request must receive a fresh replay-protection nonce", nonce, second["X-Jarvis-Nonce"])
        } finally {
            preferences.edit().remove("paired_termux_device_id").commit()
            runCatching {
                KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
            }
        }
    }

    private fun sha256(value: String): String =
        MessageDigest.getInstance("SHA-256").digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
}
