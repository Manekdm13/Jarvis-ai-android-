package com.manekdm13.jarvis

import android.content.Context
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class ConversationMemoryRecoveryTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun unreadableEncryptedHistoryIsPreservedAndCannotBeOverwritten() {
        val preferences = context.getSharedPreferences("jarvis_private_memory", Context.MODE_PRIVATE)
        val original = preferences.getString("conversation_ciphertext", null)
        val malformed = "not-valid-encrypted-history"
        try {
            assertTrue(preferences.edit().putString("conversation_ciphertext", malformed).commit())

            val memory = ConversationMemory(context)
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
    fun healthyHistoryCanBeSavedAndRestoredAcrossInstances() {
        val preferences = context.getSharedPreferences("jarvis_private_memory", Context.MODE_PRIVATE)
        val original = preferences.getString("conversation_ciphertext", null)
        try {
            preferences.edit().remove("conversation_ciphertext").commit()
            val expected = listOf("YOU: hello", "JARVIS: hello there")
            assertTrue(ConversationMemory(context).save(expected))
            val restored = ConversationMemory(context)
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
