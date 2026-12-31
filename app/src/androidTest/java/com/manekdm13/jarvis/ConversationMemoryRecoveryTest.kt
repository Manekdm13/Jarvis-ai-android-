package com.manekdm13.jarvis

import android.content.Context
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.After
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class ConversationMemoryRecoveryTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext
    private val preferencesName = "jarvis_private_memory_test_" + UUID.randomUUID()
    private val keyAlias = "jarvis_private_memory_test_" + UUID.randomUUID().toString().replace("-", "")
    private val aiModePreferencesName = "jarvis_settings_test_" + UUID.randomUUID()

    private fun memory() = ConversationMemory(context, preferencesName, keyAlias)

    @After
    fun cleanIsolatedPreferences() {
        context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE).edit().clear().commit()
        context.getSharedPreferences(aiModePreferencesName, Context.MODE_PRIVATE).edit().clear().commit()
        KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
    }

    @Test
    fun unreadableEncryptedHistoryIsPreservedAndCannotBeOverwritten() {
        val preferences = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        val original = preferences.getString("conversation_ciphertext", null)
        val malformed = "not-valid-encrypted-history"
        try {
            assertTrue(preferences.edit().putString("conversation_ciphertext", malformed).commit())

            val memory = memory()
            assertTrue("Unreadable history should not crash startup", memory.load().isEmpty())
            assertNotNull("The user should receive a diagnosis", memory.loadError)
            assertFalse("A failed restore must not overwrite the original ciphertext",
                memory.save(listOf("replacement conversation")))
            assertEquals("Original encrypted data must remain available for recovery",
                malformed, preferences.getString("conversation_ciphertext", null))
        } finally {
            val editor = preferences.edit()
            if (original == null) editor.remove("conversation_ciphertext")
            else editor.putString("conversation_ciphertext", original)
            editor.commit()
        }
    }

    @Test
    fun wrongPreferenceTypeIsReportedAndOriginalValueIsPreserved() {
        val preferences = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        val original = preferences.all["conversation_ciphertext"]
        try {
            assertTrue(preferences.edit().putInt("conversation_ciphertext", 42).commit())
            val memory = memory()
            assertTrue("Malformed storage should fail closed without crashing startup", memory.load().isEmpty())
            assertNotNull("The malformed preference type should be diagnosed", memory.loadError)
            assertFalse("Malformed storage must not be overwritten", memory.save(listOf("replacement")))
            assertEquals("The original malformed value must be retained for recovery", 42,
                preferences.all["conversation_ciphertext"])
        } finally {
            val editor = preferences.edit()
            when (original) {
                null -> editor.remove("conversation_ciphertext")
                is String -> editor.putString("conversation_ciphertext", original)
                is Int -> editor.putInt("conversation_ciphertext", original)
                is Long -> editor.putLong("conversation_ciphertext", original)
                is Boolean -> editor.putBoolean("conversation_ciphertext", original)
                is Float -> editor.putFloat("conversation_ciphertext", original)
                is Set<*> -> editor.putStringSet("conversation_ciphertext", original.filterIsInstance<String>().toSet())
            }
            editor.commit()
        }
    }

    @Test
    fun malformedAiModePreferenceBlocksBothNetworkAndLocalInference() {
        val preferences = context.getSharedPreferences(aiModePreferencesName, Context.MODE_PRIVATE)
        val original = preferences.all["ai_mode"]
        try {
            assertTrue(preferences.edit().putInt("ai_mode", 9).commit())
            val mode = AiNetworkPolicy.readMode(preferences)
            assertEquals("INVALID", mode)
            assertFalse(AiNetworkPolicy.isOnlineAiAllowed(mode))
            assertFalse(AiNetworkPolicy.isLocalAiAllowed(mode))
        } finally {
            val editor = preferences.edit()
            when (original) {
                null -> editor.remove("ai_mode")
                is String -> editor.putString("ai_mode", original)
                is Int -> editor.putInt("ai_mode", original)
                is Long -> editor.putLong("ai_mode", original)
                is Boolean -> editor.putBoolean("ai_mode", original)
                is Float -> editor.putFloat("ai_mode", original)
                is Set<*> -> editor.putStringSet("ai_mode", original.filterIsInstance<String>().toSet())
            }
            editor.commit()
        }
    }

    @Test
    fun healthyHistoryCanBeSavedAndRestoredAcrossInstances() {
        val preferences = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        val original = preferences.getString("conversation_ciphertext", null)
        try {
            preferences.edit().remove("conversation_ciphertext").commit()
            val expected = listOf("YOU: hello", "JARVIS: hello there")
            assertTrue(memory().save(expected))
            val restored = memory()
            assertEquals(expected, restored.load())
            assertEquals(null, restored.loadError)
        } finally {
            val editor = preferences.edit()
            if (original == null) editor.remove("conversation_ciphertext")
            else editor.putString("conversation_ciphertext", original)
            editor.commit()
        }
    }
    @Test
    fun saveWithoutPriorLoadCannotReplaceCiphertextAfterKeystoreKeyLoss() {
        val preferencesName = "jarvis_conversation_key_loss_" + UUID.randomUUID()
        val keyAlias = "jarvis_conversation_key_loss_" + UUID.randomUUID().toString().replace("-", "")
        val preferences = context.getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        try {
            val memory = ConversationMemory(context, preferencesName, keyAlias)
            assertTrue(memory.save(listOf("original private history")))
            val originalCiphertext = preferences.getString("conversation_ciphertext", null)
            assertNotNull(originalCiphertext)

            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)

            val restored = ConversationMemory(context, preferencesName, keyAlias)
            assertFalse("A save without load must not overwrite data encrypted by a missing key.",
                restored.save(listOf("replacement history")))
            assertNotNull(restored.loadError)
            assertEquals(originalCiphertext, preferences.getString("conversation_ciphertext", null))
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            assertFalse(keyStore.containsAlias(keyAlias))
        } finally {
            preferences.edit().clear().commit()
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(keyAlias)
        }
    }

}
