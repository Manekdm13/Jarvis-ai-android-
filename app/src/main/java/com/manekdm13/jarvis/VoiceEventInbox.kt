package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Encrypted, device-local inbox for voice transcripts received while the chat UI
 * is detached. The foreground service persists before broadcasting; the Activity
 * acknowledges only after handing an item to its conversation handler.
 */
internal class VoiceEventInbox(
    context: Context,
    preferencesName: String = PREFERENCES_NAME,
    private val keyAlias: String = KEY_ALIAS,
) {
    data class TranscriptEvent(val id: String, val transcript: String, val createdAtMillis: Long)

    var loadError: String? = null
        private set

    private val preferences = (context.applicationContext ?: context)
        .getSharedPreferences(preferencesName, Context.MODE_PRIVATE)

    fun enqueueTranscript(transcript: String): TranscriptEvent? = synchronized(LOCK) {
        val clean = transcript.trim()
        if (clean.isBlank()) return@synchronized null
        val events = loadForMutation()
        if (events.size >= MAX_PENDING_EVENTS) {
            loadError = "Voice transcript inbox is full. Open JARVIS to process pending messages."
            return@synchronized null
        }
        val event = TranscriptEvent(UUID.randomUUID().toString(), clean, System.currentTimeMillis())
        persist(events + event)
        event
    }

    fun pending(): List<TranscriptEvent> = synchronized(LOCK) {
        loadForMutation().toList()
    }

    fun acknowledge(eventId: String): Boolean = synchronized(LOCK) {
        if (eventId.isBlank()) return@synchronized false
        val events = loadForMutation()
        if (events.none { it.id == eventId }) return@synchronized false
        persist(events.filterNot { it.id == eventId })
        true
    }

    private fun loadForMutation(): List<TranscriptEvent> {
        return try {
            val encrypted = preferences.readStringOrThrow(KEY_CIPHERTEXT)
            val events = if (encrypted == null) emptyList() else decode(decrypt(encrypted))
            loadError = null
            events
        } catch (_: Exception) {
            loadError = "The encrypted voice inbox could not be opened. Pending transcripts were preserved."
            throw IllegalStateException(loadError)
        }
    }

    private fun decode(raw: String): List<TranscriptEvent> {
        val array = JSONArray(raw)
        val events = (0 until array.length()).map { index ->
            val item = requireNotNull(array.optJSONObject(index)) { "Voice inbox entry is invalid." }
            val id = item.optString("id").trim()
            val transcript = item.optString("transcript").trim()
            require(id.isNotBlank() && transcript.isNotBlank()) { "Voice inbox entry is incomplete." }
            TranscriptEvent(id, transcript, item.optLong("createdAtMillis"))
        }
        require(events.map { it.id }.distinct().size == events.size) { "Voice inbox contains duplicate event IDs." }
        return events
    }

    private fun persist(events: List<TranscriptEvent>) {
        check(loadError == null) { loadError ?: "Voice inbox is unavailable; refusing to overwrite pending transcripts." }
        val array = JSONArray()
        events.forEach { event ->
            array.put(JSONObject().apply {
                put("id", event.id)
                put("transcript", event.transcript)
                put("createdAtMillis", event.createdAtMillis)
            })
        }
        val encrypted = encrypt(array.toString())
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypted).commit()) {
            "Could not persist the encrypted voice inbox."
        }
    }

    private fun encrypt(plainText: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val ciphertext = cipher.doFinal(plainText.toByteArray(StandardCharsets.UTF_8))
        return Base64.encodeToString(iv + ciphertext, Base64.NO_WRAP)
    }

    private fun decrypt(encoded: String): String {
        val packed = Base64.decode(encoded, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Stored voice inbox is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, getExistingKey(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        return String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
    }

    private fun getExistingKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        return keyStore.getKey(keyAlias, null) as? SecretKey
            ?: throw IllegalStateException(
                "The encrypted voice inbox key is missing. Pending transcript ciphertext was preserved."
            )
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(keyAlias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                keyAlias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build()
        )
        return generator.generateKey()
    }

    private companion object {
        val LOCK = Any()
        const val PREFERENCES_NAME = "jarvis_voice_event_inbox"
        const val KEY_CIPHERTEXT = "transcripts_ciphertext_v1"
        const val KEY_ALIAS = "jarvis_voice_event_inbox_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_PENDING_EVENTS = 100
    }
}
