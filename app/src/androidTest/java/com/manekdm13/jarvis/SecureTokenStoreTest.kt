package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class SecureTokenStoreTest {
    @Test
    fun malformedTokenPreferenceTypeIsPreservedAndCannotBeOverwritten() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferencesName = "jarvis_secure_token_type_test_" + UUID.randomUUID()
        val keyAlias = "jarvis_secure_token_type_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(preferencesName, 0)
        try {
            assertTrue(preferences.edit().putInt("gateway_token", 42).commit())
            assertThrows(IllegalStateException::class.java) {
                SecureTokenStore.load(context, preferencesName, keyAlias)
            }
            assertThrows(IllegalStateException::class.java) {
                SecureTokenStore.save(context, "replacement-token", preferencesName, keyAlias)
            }
            assertEquals(42, preferences.all["gateway_token"])
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(keyAlias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
        }
    }

    @Test
    fun missingKeystoreKeyNeverSilentlyReplacesSavedGatewayToken() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferencesName = "jarvis_secure_token_test_" + UUID.randomUUID()
        val keyAlias = "jarvis_secure_token_test_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(preferencesName, 0)
        try {
            SecureTokenStore.save(context, "original-private-token", preferencesName, keyAlias)
            val originalCiphertext = preferences.getString("gateway_token", null)
            assertTrue(!originalCiphertext.isNullOrBlank())

            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)

            assertThrows(IllegalStateException::class.java) {
                SecureTokenStore.load(context, preferencesName, keyAlias)
            }
            assertThrows(IllegalStateException::class.java) {
                SecureTokenStore.save(context, "replacement-token", preferencesName, keyAlias)
            }
            assertEquals(originalCiphertext, preferences.getString("gateway_token", null))
            assertFalse(KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.containsAlias(keyAlias))

            SecureTokenStore.clear(context, preferencesName)
            SecureTokenStore.save(context, "new-token-after-explicit-clear", preferencesName, keyAlias)
            assertEquals("new-token-after-explicit-clear", SecureTokenStore.load(context, preferencesName, keyAlias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
        }
    }
}
