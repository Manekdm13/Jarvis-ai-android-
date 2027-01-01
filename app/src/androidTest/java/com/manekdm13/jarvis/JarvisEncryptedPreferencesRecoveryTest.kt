package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class JarvisEncryptedPreferencesRecoveryTest {
    @Test
    fun missingKeyCannotBeRecreatedToDecryptOrOverwriteExistingCiphertext() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_encrypted_recovery_" + UUID.randomUUID()
        val alias = "jarvis_encrypted_recovery_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        try {
            val store = JarvisEncryptedPreferences(context, name, alias)
            assertTrue(store.putStrings(mapOf("paired_device_id" to "device-123")))
            val ciphertext = preferences.getString("paired_device_id", null)
            assertTrue(ciphertext!!.startsWith("enc:v1:"))

            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
            val restored = JarvisEncryptedPreferences(context, name, alias)
            assertThrows(IllegalStateException::class.java) {
                restored.getString("paired_device_id", null)
            }
            assertFalse(
                "A replacement write must fail closed when existing ciphertext cannot be decrypted.",
                restored.putStrings(mapOf("paired_device_id" to "replacement-device"))
            )
            assertEquals(ciphertext, preferences.getString("paired_device_id", null))
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(alias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }

    @Test
    fun mixedLegacyMigrationDoesNotCreateReplacementKeyBesideCiphertext() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_encrypted_mixed_" + UUID.randomUUID()
        val alias = "jarvis_encrypted_mixed_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        try {
            val store = JarvisEncryptedPreferences(context, name, alias)
            assertTrue(store.putStrings(mapOf("current" to "ciphertext survives")))
            val ciphertext = preferences.getString("current", null)
            preferences.edit().putString("legacy", "plaintext survives").commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)

            // Construction intentionally remains non-fatal so settings can open;
            // the first read of encrypted data must surface the missing-key error.
            val restored = JarvisEncryptedPreferences(context, name, alias)
            assertThrows(IllegalStateException::class.java) {
                restored.getString("current", null)
            }
            assertEquals(ciphertext, preferences.getString("current", null))
            assertEquals("plaintext survives", preferences.getString("legacy", null))
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(alias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }
}
