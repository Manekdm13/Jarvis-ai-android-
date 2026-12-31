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

/** Immutable audit event for one self-improvement run transition or observation. */
data class JarvisImprovementEvent(
    val id: String = UUID.randomUUID().toString(),
    val missionId: String,
    val findingId: String,
    val state: JarvisImprovementState,
    val detail: String,
    val createdAtMillis: Long = System.currentTimeMillis(),
    val iteration: Int = 0
) {
    init {
        require(id.isNotBlank() && missionId.isNotBlank() && findingId.isNotBlank())
        require(detail.isNotBlank())
        require(createdAtMillis >= 0L && iteration >= 0)
    }
}

/**
 * Keystore-encrypted, append-only improvement audit history.
 * Corrupt history is preserved and writes fail closed instead of replacing it.
 */
internal class JarvisSelfImprovementRunHistoryStore(context: Context) {
    private val preferences = context.applicationContext
        .getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    var loadError: String? = null
        private set

    fun loadAll(): List<JarvisImprovementEvent> = synchronized(LOCK) {
        loadError = null
        try {
            val encrypted = preferences.readStringPreservingType(KEY_CIPHERTEXT, null)
                ?: return@synchronized emptyList()
            decode(decrypt(encrypted))
        } catch (_: Exception) {
            loadError = "The encrypted self-improvement history could not be opened. Stored data was preserved."
            emptyList()
        }
    }

    fun append(event: JarvisImprovementEvent) = synchronized(LOCK) {
        val existing = loadForMutation()
        require(existing.none { it.id == event.id }) { "Duplicate improvement event ID." }
        write((existing + event).takeLast(MAX_EVENTS))
    }

    fun eventsForMission(missionId: String): List<JarvisImprovementEvent> {
        require(missionId.isNotBlank())
        return loadAll().filter { it.missionId == missionId }
    }

    private fun loadForMutation(): List<JarvisImprovementEvent> {
        val events = loadAll()
        check(loadError == null) {
            loadError ?: "Improvement history is unavailable; refusing to overwrite stored data."
        }
        return events
    }

    private fun decode(raw: String): List<JarvisImprovementEvent> {
        val array = JSONArray(raw)
        val events = (0 until array.length()).map { index ->
            val item = requireNotNull(array.optJSONObject(index)) { "History entry $index is not an object." }
            JarvisImprovementEvent(
                id = item.getString("id"),
                missionId = item.getString("missionId"),
                findingId = item.getString("findingId"),
                state = JarvisImprovementState.valueOf(item.getString("state")),
                detail = item.getString("detail"),
                createdAtMillis = item.getLong("createdAtMillis"),
                iteration = item.getInt("iteration")
            )
        }
        require(events.map { it.id }.distinct().size == events.size) { "History contains duplicate event IDs." }
        return events
    }

    private fun write(events: List<JarvisImprovementEvent>) {
        val array = JSONArray()
        events.forEach { event ->
            array.put(JSONObject().apply {
                put("id", event.id)
                put("missionId", event.missionId)
                put("findingId", event.findingId)
                put("state", event.state.name)
                put("detail", event.detail)
                put("createdAtMillis", event.createdAtMillis)
                put("iteration", event.iteration)
            })
        }
        val encrypted = encrypt(array.toString())
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypted).commit()) {
            "Could not persist encrypted self-improvement history."
        }
    }

    private fun encrypt(value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val ciphertext = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        return Base64.encodeToString(iv + ciphertext, Base64.NO_WRAP)
    }

    private fun decrypt(value: String): String {
        val packed = Base64.decode(value, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Improvement history is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, JarvisAndroidKeystore.requireExistingAesKey(KEY_ALIAS), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        return String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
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
        const val PREFERENCES_NAME = "jarvis_self_improvement_history"
        const val KEY_CIPHERTEXT = "history_ciphertext_v1"
        const val KEY_ALIAS = "jarvis_self_improvement_history_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_EVENTS = 500
    }
}
