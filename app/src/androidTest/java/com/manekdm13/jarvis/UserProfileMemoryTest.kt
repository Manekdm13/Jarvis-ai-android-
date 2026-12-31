package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertThrows
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class UserProfileMemoryTest {
    @Test
    fun missingKeystoreKeyPreservesProfileCiphertextAndRejectsReplacement() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferencesName = "jarvis_profile_missing_key_" + UUID.randomUUID()
        val keyAlias = "jarvis_profile_missing_key_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(preferencesName, 0)
        val originalProfile = "private owner context"
        try {
            val initial = UserProfileMemory(context, preferencesName, keyAlias)
            initial.save(originalProfile)
            val originalCiphertext = preferences.getString("profile_ciphertext", null)
            assertNotNull(originalCiphertext)
            assertFalse(originalCiphertext!!.contains(originalProfile))
    
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            keyStore.deleteEntry(keyAlias)
    
            val restored = UserProfileMemory(context, preferencesName, keyAlias)
            assertEquals("", restored.load())
            assertNotNull(restored.loadError)
            assertEquals(originalCiphertext, preferences.getString("profile_ciphertext", null))
            assertThrows(IllegalStateException::class.java) {
                restored.save("replacement must not overwrite unreadable data")
            }
            assertEquals(originalCiphertext, preferences.getString("profile_ciphertext", null))
    
            val reloadedKeyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            assertFalse(reloadedKeyStore.containsAlias(keyAlias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
        }
    }
}
