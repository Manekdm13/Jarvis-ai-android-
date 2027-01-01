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
    fun wrongTypedPreferenceIsPreservedAndCannotBeReplaced() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val name = "jarvis_wrong_type_test_" + UUID.randomUUID()
        val alias = "jarvis_wrong_type_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(name, 0)
        try {
            assertTrue(preferences.edit().putInt("mission_payload", 23).commit())
            val store = JarvisEncryptedPreferences(context, name, alias)
            assertThrows(IllegalStateException::class.java) {
                store.getString("mission_payload", null)
            }
            assertFalse("A malformed value must not be replaced by an encrypted string",
                store.putStrings(mapOf("mission_payload" to "replacement")))
            assertEquals(23, preferences.all["mission_payload"])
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

            val restored = JarvisEncryptedPreferences(context, name, alias)
            assertThrows(IllegalStateException::class.java) {
                restored.getString("encrypted_value", null)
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
    fun malformedLegacyFolderPreferenceIsReportedAndPreserved() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val legacyName = "jarvis_library_legacy_type_" + UUID.randomUUID()
        val secureName = "jarvis_library_secure_type_" + UUID.randomUUID()
        val alias = "jarvis_library_type_" + UUID.randomUUID().toString().replace("-", "")
        val legacy = context.getSharedPreferences(legacyName, 0)
        try {
            assertTrue(legacy.edit().putInt("library_tree_uri", 17).commit())
            assertEquals(null, JarvisPersonalLibrary.savedFolder(context, legacyName, secureName, alias))
            assertTrue("The malformed legacy preference should be diagnosed",
                !JarvisPersonalLibrary.folderStorageError.isNullOrBlank())
            assertEquals("The original malformed value must be preserved", 17,
                legacy.all["library_tree_uri"])
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(alias))
        } finally {
            legacy.edit().clear().commit()
            context.getSharedPreferences(secureName, 0).edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }

    @Test
    fun malformedLegacyValueDoesNotBlockValidEncryptedFolderPermission() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val legacyName = "jarvis_library_legacy_valid_" + UUID.randomUUID()
        val secureName = "jarvis_library_secure_valid_" + UUID.randomUUID()
        val alias = "jarvis_library_valid_" + UUID.randomUUID().toString().replace("-", "")
        val legacy = context.getSharedPreferences(legacyName, 0)
        val secure = JarvisEncryptedPreferences(context, secureName, alias)
        val expected = android.net.Uri.parse("content://com.android.externalstorage.documents/tree/primary%3ADocuments")
        try {
            assertTrue(secure.putStrings(mapOf("library_tree_uri" to expected.toString())))
            assertTrue(legacy.edit().putInt("library_tree_uri", 19).commit())
            assertEquals(expected, JarvisPersonalLibrary.savedFolder(context, legacyName, secureName, alias))
            assertTrue("The malformed legacy preference should be diagnosed",
                !JarvisPersonalLibrary.folderStorageError.isNullOrBlank())
            assertEquals(19, legacy.all["library_tree_uri"])
        } finally {
            legacy.edit().clear().commit()
            context.getSharedPreferences(secureName, 0).edit().clear().commit()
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
