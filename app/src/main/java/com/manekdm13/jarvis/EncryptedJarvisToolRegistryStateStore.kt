package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keystore-backed durable state for tool rate windows and idempotency reservations/results.
 * Corrupt or undecryptable state throws; the registry then blocks tool execution.
 */
internal class EncryptedJarvisToolRegistryStateStore(context: Context) : JarvisToolRegistryStateStore {
    private val preferences = context.applicationContext.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    override fun load(): JarvisToolRegistrySnapshot = synchronized(LOCK) {
        val packed = preferences.getString(KEY_CIPHERTEXT, null) ?: return@synchronized JarvisToolRegistrySnapshot()
        val root = JSONObject(decrypt(packed))
        val rateWindows = linkedMapOf<String, List<Long>>()
        val rates = root.optJSONObject("rateWindows") ?: JSONObject()
        val rateKeys = rates.keys()
        while (rateKeys.hasNext()) {
            val key = rateKeys.next()
            val values = rates.getJSONArray(key)
            rateWindows[key] = (0 until values.length()).map { values.getLong(it) }.takeLast(MAX_RATE_EVENTS_PER_TOOL)
        }

        val idempotency = linkedMapOf<String, JarvisToolRegistryCachedExecution>()
        val entries = root.optJSONArray("idempotency") ?: JSONArray()
        require(entries.length() <= MAX_CACHED_ENTRIES) { "Tool state exceeds its entry limit." }
        for (index in 0 until entries.length()) {
            val item = requireNotNull(entries.optJSONObject(index))
            val resultJson = item.optJSONObject("result")
            val result = resultJson?.let { encoded ->
                val provenanceJson = encoded.optJSONObject("provenance")
                val provenance = provenanceJson?.let {
                    JarvisToolProvenance(
                        toolId = it.getString("toolId"),
                        idempotencyKey = it.getString("idempotencyKey"),
                        startedAtMillis = it.getLong("startedAtMillis"),
                        completedAtMillis = it.getLong("completedAtMillis"),
                        source = it.getString("source"),
                        cached = false
                    )
                }
                JarvisToolResult(
                    ok = encoded.getBoolean("ok"),
                    output = encoded.optString("output").takeIf { it.isNotBlank() }?.let(::JSONObject),
                    error = encoded.optString("error").takeIf { it.isNotBlank() },
                    provenance = provenance
                )
            }
            val key = item.getString("key")
            require(key.isNotBlank())
            idempotency[key] = JarvisToolRegistryCachedExecution(
                inputDigest = item.getString("inputDigest"),
                result = result,
                inProgress = item.getBoolean("inProgress")
            )
        }
        JarvisToolRegistrySnapshot(rateWindows, idempotency)
    }

    override fun save(snapshot: JarvisToolRegistrySnapshot): Boolean = synchronized(LOCK) {
        if (snapshot.idempotency.size > MAX_CACHED_ENTRIES) return@synchronized false
        val root = JSONObject()
        val rates = JSONObject()
        snapshot.rateWindows.forEach { (tool, timestamps) ->
            rates.put(tool, JSONArray(timestamps.takeLast(MAX_RATE_EVENTS_PER_TOOL)))
        }
        root.put("rateWindows", rates)
        val entries = JSONArray()
        snapshot.idempotency.forEach { (key, cached) ->
            val item = JSONObject()
                .put("key", key)
                .put("inputDigest", cached.inputDigest)
                .put("inProgress", cached.inProgress)
            cached.result?.let { result ->
                val encoded = JSONObject().put("ok", result.ok)
                    .put("output", result.output?.toString())
                    .put("error", result.error)
                result.provenance?.let { provenance ->
                    encoded.put("provenance", JSONObject()
                        .put("toolId", provenance.toolId)
                        .put("idempotencyKey", provenance.idempotencyKey)
                        .put("startedAtMillis", provenance.startedAtMillis)
                        .put("completedAtMillis", provenance.completedAtMillis)
                        .put("source", provenance.source))
                }
                item.put("result", encoded)
            }
            entries.put(item)
        }
        root.put("idempotency", entries)
        val encrypted = encrypt(root.toString())
        if (encrypted.length > MAX_CIPHERTEXT_CHARS) return@synchronized false
        preferences.edit().putString(KEY_CIPHERTEXT, encrypted).commit()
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
        require(packed.size > IV_LENGTH + TAG_LENGTH_BITS / 8) { "Encrypted tool state is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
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
        const val PREFERENCES_NAME = "jarvis_tool_registry_state"
        const val KEY_CIPHERTEXT = "registry_state_ciphertext_v1"
        const val KEY_ALIAS = "jarvis_tool_registry_state_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_CACHED_ENTRIES = 256
        const val MAX_RATE_EVENTS_PER_TOOL = 1_000
        const val MAX_CIPHERTEXT_CHARS = 700_000
    }
}
