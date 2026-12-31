package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import java.security.KeyStore
import org.junit.Test
import java.util.UUID

class JarvisEncryptedPreferencesTest {
    @Test
    fun valuesAreEncryptedAndSurviveStoreRecreation() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_encrypted_test_" + UUID.randomUUID()
        val alias = "jarvis_encrypted_test_" + UUID.randomUUID().toString().replace("-", "")
        val store = JarvisEncryptedPreferences(context, name, alias)
        val secret = "{\"mission\":\"approved private work\"}"

        assertTrue(store.putStrings(mapOf("mission_payload" to secret)))
        val raw = context.getSharedPreferences(name, 0).getString("mission_payload", null)
        assertTrue(raw!!.startsWith("enc:v1:"))
        assertFalse(raw.contains("approved private work"))
        assertEquals(secret, JarvisEncryptedPreferences(context, name, alias)
            .getString("mission_payload", null))
    }

    @Test
    fun missingKeystoreKeyDoesNotCreateReplacementOrDestroyCiphertext() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_missing_key_test_" + UUID.randomUUID()
        val alias = "jarvis_missing_key_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        val store = JarvisEncryptedPreferences(context, name, alias)
        assertTrue(store.putStrings(mapOf("mission_payload" to "keep this encrypted data")))
        val originalCiphertext = preferences.getString("mission_payload", null)

        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        keyStore.deleteEntry(alias)

        assertThrows(IllegalStateException::class.java) {
            JarvisEncryptedPreferences(context, name, alias).getString("mission_payload", null)
        }
        assertEquals(originalCiphertext, preferences.getString("mission_payload", null))
        assertFalse(
            "A direct replacement must not create a new key and overwrite unreadable ciphertext.",
            JarvisEncryptedPreferences(context, name, alias).putStrings(mapOf("mission_payload" to "replacement"))
        )
        assertEquals(originalCiphertext, preferences.getString("mission_payload", null))
        val reloadedKeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        assertFalse(reloadedKeyStore.containsAlias(alias))
        preferences.edit().clear().commit()
        reloadedKeyStore.deleteEntry(alias)
    }

    @Test
    fun putStringsCannotReplaceCiphertextWhenKeystoreKeyIsMissing() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_missing_key_write_test_" + UUID.randomUUID()
        val alias = "jarvis_missing_key_write_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        try {
            val store = JarvisEncryptedPreferences(context, name, alias)
            assertTrue(store.putStrings(mapOf("mission_payload" to "original secret")))
            val originalCiphertext = preferences.getString("mission_payload", null)
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)

            assertThrows(IllegalStateException::class.java) {
                JarvisEncryptedPreferences(context, name, alias)
                    .putStrings(mapOf("mission_payload" to "replacement secret"))
            }
            assertEquals(originalCiphertext, preferences.getString("mission_payload", null))
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(alias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }

    @Test
    fun legacyMigrationCannotCreateReplacementKeyBesideExistingCiphertext() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_mixed_legacy_test_" + UUID.randomUUID()
        val alias = "jarvis_mixed_legacy_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        try {
            val store = JarvisEncryptedPreferences(context, name, alias)
            assertTrue(store.putStrings(mapOf("encrypted_value" to "preserve me")))
            val encrypted = preferences.getString("encrypted_value", null)
            preferences.edit().putString("legacy_value", "legacy plaintext").commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)

            assertThrows(IllegalStateException::class.java) {
                JarvisEncryptedPreferences(context, name, alias)
            }
            assertEquals(encrypted, preferences.getString("encrypted_value", null))
            assertEquals("legacy plaintext", preferences.getString("legacy_value", null))
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(alias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }

    @Test
    fun legacyPlaintextValuesAreMigratedBeforeBeingReturned() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_legacy_test_" + UUID.randomUUID()
        val alias = "jarvis_legacy_test_" + UUID.randomUUID().toString().replace("-", "")
        context.getSharedPreferences(name, 0).edit()
            .putString("dispatch_payload_old", "legacy-approved-payload")
            .commit()

        val store = JarvisEncryptedPreferences(context, name, alias)
        assertEquals("legacy-approved-payload", store.getString("dispatch_payload_old", null))
        val raw = context.getSharedPreferences(name, 0).getString("dispatch_payload_old", null)
        assertTrue(raw!!.startsWith("enc:v1:"))
        assertFalse(raw.contains("legacy-approved-payload"))
    }
}
