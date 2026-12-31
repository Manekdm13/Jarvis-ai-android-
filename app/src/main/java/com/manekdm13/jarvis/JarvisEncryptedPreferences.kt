package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Per-value AES-256-GCM storage backed by a non-exportable Android Keystore key.
 * AAD binds ciphertext to its preference key, preventing value swapping between records.
 */
internal class JarvisEncryptedPreferences(
    context: Context,
    private val preferencesName: String,
    private val keyAlias: String,
) {
    private val preferences = (context.applicationContext ?: context).getSharedPreferences(
        preferencesName, Context.MODE_PRIVATE
    )

    init {
        migrateLegacyPlaintext()
    }

    fun getString(key: String, defaultValue: String?): String? = synchronized(preferences) {
        // Read from the typed snapshot instead of SharedPreferences.getString(), which
        // throws an unhelpful ClassCastException when a damaged/migrated entry has a
        // different primitive type. Preserve the original value and fail closed.
        val raw = preferences.all[key] ?: return@synchronized defaultValue
        val stored = raw as? String
            ?: throw IllegalStateException(
                "Stored encrypted preference '$key' has an unexpected type. The original value was preserved."
            )
        if (stored.startsWith(PREFIX)) {
            return@synchronized decrypt(key, stored.removePrefix(PREFIX))
        }
        // Never create a replacement key while any ciphertext is still protected by
        // the missing key. That would permanently strand the older encrypted values.
        if (preferences.all.values.any { it is String && it.startsWith(PREFIX) }) {
            getExistingKey()
        }
        val encrypted = PREFIX + encrypt(key, stored)
        check(preferences.edit().putString(key, encrypted).commit()) {
            "Could not migrate legacy preference into encrypted storage."
        }
        stored
    }

    fun putStrings(values: Map<String, String>): Boolean = synchronized(preferences) {
        if (values.isEmpty()) return@synchronized true
        try {
            values.keys.forEach { require(it.isNotBlank()) }
            if (preferences.all.values.any { it is String && it.startsWith(PREFIX) }) getExistingKey()
            values.keys.filter(preferences::contains).forEach { key -> getString(key, null) }
        } catch (_: Exception) {
            return@synchronized false
        }
        val editor = preferences.edit()
        values.forEach { (key, value) ->
            editor.putString(key, PREFIX + encrypt(key, value))
        }
        editor.commit()
    }

    fun allStringEntries(): Map<String, String> = synchronized(preferences) {
        preferences.all.keys.mapNotNull { key ->
            getString(key, null)?.let { key to it }
        }.toMap()
    }

    private fun migrateLegacyPlaintext() = synchronized(preferences) {
        val entries = preferences.all
        val hasEncryptedValues = entries.values.any { it is String && it.startsWith(PREFIX) }
        if (hasEncryptedValues && runCatching { getExistingKey() }.isFailure) return@synchronized
        val legacy = entries.entries.mapNotNull { entry ->
            val value = entry.value as? String ?: return@mapNotNull null
            if (value.startsWith(PREFIX)) null else entry.key to value
        }
        if (legacy.isEmpty()) return@synchronized
        try {
            val editor = preferences.edit()
            legacy.forEach { (key, value) -> editor.putString(key, PREFIX + encrypt(key, value)) }
            check(editor.commit()) { "Could not securely migrate existing device-dispatch preferences." }
        } catch (_: Exception) {
            // Keep every original plaintext/ciphertext entry intact. A later read
            // reports the error; construction must not crash the whole settings UI.
        }
    }

    private fun encrypt(key: String, value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        val hasExistingEncryptedValues = preferences.all.values.any { it is String && it.startsWith(PREFIX) }
        val encryptionKey = if (hasExistingEncryptedValues) getExistingKey() else getOrCreateKey()
        cipher.init(Cipher.ENCRYPT_MODE, encryptionKey)
        cipher.updateAAD(key.toByteArray(StandardCharsets.UTF_8))
        val encrypted = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        return Base64.encodeToString(cipher.iv + encrypted, Base64.NO_WRAP)
    }

    private fun decrypt(key: String, value: String): String {
        val packed = Base64.decode(value, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Encrypted preference is truncated." }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            getExistingKey(),
            GCMParameterSpec(TAG_LENGTH_BITS, packed.copyOfRange(0, IV_LENGTH)),
        )
        cipher.updateAAD(key.toByteArray(StandardCharsets.UTF_8))
        return String(
            cipher.doFinal(packed.copyOfRange(IV_LENGTH, packed.size)),
            StandardCharsets.UTF_8,
        )
    }

    private fun getExistingKey(): SecretKey {
        val store = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        return store.getKey(keyAlias, null) as? SecretKey
            ?: throw IllegalStateException(
                "The encryption key for preference storage is missing. Existing ciphertext was preserved; do not overwrite it."
            )
    }

    private fun getOrCreateKey(): SecretKey {
        val store = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (store.getKey(keyAlias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                keyAlias,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT,
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build(),
        )
        return generator.generateKey()
    }

    private companion object {
        const val PREFIX = "enc:v1:"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
    }
}
