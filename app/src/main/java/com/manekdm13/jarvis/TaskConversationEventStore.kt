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

/** Durable encrypted outbox for background-task updates destined for the main conversation. */
internal class TaskConversationEventStore(context: Context) {
    data class Event(val id: String, val taskId: String, val taskTitle: String, val kind: Kind, val message: String, val createdAtMillis: Long)
    enum class Kind { STARTED, PROGRESS, WAITING_FOR_APPROVAL, COMPLETED, FAILED, CANCELLED }

    private val preferences = context.applicationContext.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    fun append(taskId: String, taskTitle: String, kind: Kind, message: String): Event = synchronized(LOCK) {
        require(taskId.isNotBlank() && taskTitle.isNotBlank() && message.isNotBlank())
        val current = read()
        check(current.size < MAX_EVENTS) { "Task conversation outbox is full; pending updates were preserved." }
        val event = Event(UUID.randomUUID().toString(), taskId, taskTitle.trim(), kind, message.trim(), System.currentTimeMillis())
        persist(current + event)
        event
    }

    /** Append a remotely sourced event exactly once, even after it has been acknowledged. */
    fun appendOnce(stableId: String, taskId: String, taskTitle: String, kind: Kind, message: String): Event? = synchronized(LOCK) {
        require(stableId.isNotBlank() && taskId.isNotBlank() && taskTitle.isNotBlank() && message.isNotBlank())
        val fingerprint = java.security.MessageDigest.getInstance("SHA-256")
            .digest(stableId.toByteArray(StandardCharsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        val seen = preferences.readStringSetPreservingType(KEY_SEEN_REMOTE_IDS, emptySet())
        if (fingerprint in seen) return@synchronized null
        val current = read()
        check(current.size < MAX_EVENTS) { "Task conversation outbox is full; pending updates were preserved." }
        val event = Event("remote-$fingerprint", taskId, taskTitle.trim(), kind, message.trim(), System.currentTimeMillis())
        val nextSeen = (seen + fingerprint).toList().takeLast(MAX_SEEN_REMOTE_IDS).toSet()
        val array = JSONArray()
        (current + event).forEach { item -> array.put(JSONObject().apply {
            put("id", item.id); put("taskId", item.taskId); put("taskTitle", item.taskTitle)
            put("kind", item.kind.name); put("message", item.message); put("createdAtMillis", item.createdAtMillis)
        }) }
        check(preferences.edit()
            .putString(KEY_CIPHERTEXT, encrypt(array.toString()))
            .putStringSet(KEY_SEEN_REMOTE_IDS, nextSeen)
            .commit()) { "Could not persist the remote task conversation event." }
        event
    }

    fun pending(): List<Event> = synchronized(LOCK) { read().toList() }

    fun acknowledge(eventId: String): Boolean = synchronized(LOCK) {
        if (eventId.isBlank()) return@synchronized false
        val events = read()
        if (events.none { it.id == eventId }) return@synchronized false
        persist(events.filterNot { it.id == eventId })
        true
    }

    private fun read(): List<Event> {
        return try {
            val encoded = preferences.readStringPreservingType(KEY_CIPHERTEXT, null)
                ?: return emptyList()
            val array = JSONArray(decrypt(encoded))
            val events = (0 until array.length()).map { index ->
                val item = requireNotNull(array.optJSONObject(index))
                Event(item.getString("id"), item.getString("taskId"), item.getString("taskTitle"),
                    Kind.valueOf(item.getString("kind")), item.getString("message"), item.getLong("createdAtMillis"))
            }
            require(events.map { it.id }.distinct().size == events.size)
            events
        } catch (error: Exception) {
            throw IllegalStateException("The encrypted task conversation outbox is unreadable; stored events were preserved.", error)
        }
    }

    private fun persist(events: List<Event>) {
        val array = JSONArray()
        events.forEach { event -> array.put(JSONObject().apply {
            put("id", event.id); put("taskId", event.taskId); put("taskTitle", event.taskTitle)
            put("kind", event.kind.name); put("message", event.message); put("createdAtMillis", event.createdAtMillis)
        }) }
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypt(array.toString())).commit()) {
            "Could not persist the encrypted task conversation event."
        }
    }

    private fun encrypt(value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        return Base64.encodeToString(cipher.iv + cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8)), Base64.NO_WRAP)
    }

    private fun decrypt(value: String): String {
        val packed = Base64.decode(value, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, JarvisAndroidKeystore.requireExistingAesKey(KEY_ALIAS), GCMParameterSpec(TAG_LENGTH_BITS, packed.copyOfRange(0, IV_LENGTH)))
        return String(cipher.doFinal(packed.copyOfRange(IV_LENGTH, packed.size)), StandardCharsets.UTF_8)
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(KeyGenParameterSpec.Builder(KEY_ALIAS, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
            .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
            .setRandomizedEncryptionRequired(true).build())
        return generator.generateKey()
    }

    private companion object {
        val LOCK = Any()
        const val PREFERENCES_NAME = "jarvis_task_conversation_events"
        const val KEY_CIPHERTEXT = "events_ciphertext_v1"
        const val KEY_SEEN_REMOTE_IDS = "seen_remote_event_ids_v1"
        const val MAX_SEEN_REMOTE_IDS = 500
        const val KEY_ALIAS = "jarvis_task_conversation_events_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_EVENTS = 200
    }
}
