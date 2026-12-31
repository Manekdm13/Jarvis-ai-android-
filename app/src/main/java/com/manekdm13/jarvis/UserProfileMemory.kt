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
 * Encrypted, editable user context stored only in app-private preferences.
 * Profiles are opt-in: no personal profile is bundled or prefilled. Only saved data is sent as context.
 */
internal class UserProfileMemory(
    context: Context,
    preferencesName: String = PREFERENCES_NAME,
    private val keyAlias: String = KEY_ALIAS,
) {
    var loadError: String? = null
        private set

    private val preferences = (context.applicationContext ?: context).getSharedPreferences(preferencesName, Context.MODE_PRIVATE)

    fun load(): String {
        loadError = null
        return try {
            // Include the preference read in the recovery boundary: SharedPreferences
            // throws ClassCastException if a damaged or migrated entry has the wrong type.
            val encoded = preferences.readStringOrThrow(CIPHERTEXT_KEY) ?: return ""
            val packed = Base64.decode(encoded, Base64.NO_WRAP)
            require(packed.size > IV_LENGTH) { "Stored profile is incomplete" }
            val iv = packed.copyOfRange(0, IV_LENGTH)
            val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
            val cipher = Cipher.getInstance(TRANSFORMATION)
            cipher.init(Cipher.DECRYPT_MODE, getExistingKey(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
            String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
        } catch (_: Exception) {
            // Keep the only stored copy. A missing Keystore key or damaged ciphertext
            // requires explicit recovery; silently deleting it would be irreversible.
            loadError = "Saved profile could not be decrypted. Stored data was preserved."
            ""
        }
    }

    /** Returns only an explicitly saved profile; an unsaved suggestion is never transmitted. */
    fun loadSaved(): String {
        if (!preferences.contains(CIPHERTEXT_KEY)) return ""
        return load()
    }

    fun save(profile: String) {
        // A caller must not be able to overwrite unreadable ciphertext merely by
        // constructing a fresh instance and saving without first calling load().
        if (preferences.contains(CIPHERTEXT_KEY) && loadError == null) load()
        check(loadError == null) {
            "The existing saved profile could not be decrypted. Clear it explicitly before saving a replacement."
        }
        require(profile.length <= MAX_PROFILE_CHARS) { "Profile is too long (maximum $MAX_PROFILE_CHARS characters)." }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val ciphertext = cipher.doFinal(profile.toByteArray(StandardCharsets.UTF_8))
        val packed = ByteArray(iv.size + ciphertext.size)
        System.arraycopy(iv, 0, packed, 0, iv.size)
        System.arraycopy(ciphertext, 0, packed, iv.size, ciphertext.size)
        check(preferences.edit()
            .putString(CIPHERTEXT_KEY, Base64.encodeToString(packed, Base64.NO_WRAP))
            .remove(INITIALIZED_KEY)
            .commit()) {
            "Could not save the encrypted profile to device storage."
        }
    }

    fun clear() {
        check(preferences.edit().remove(CIPHERTEXT_KEY).remove(INITIALIZED_KEY).commit()) {
            "Could not clear the saved profile from device storage."
        }
        loadError = null
    }

    private fun getExistingKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        return keyStore.getKey(keyAlias, null) as? SecretKey
            ?: throw IllegalStateException(
                "The saved-profile encryption key is missing. Existing ciphertext was preserved."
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
                .setKeySize(256)
                .setRandomizedEncryptionRequired(true)
                .build()
        )
        return generator.generateKey()
    }

    private companion object {
        const val PREFERENCES_NAME = "jarvis_private_profile"
        const val CIPHERTEXT_KEY = "profile_ciphertext"
        const val INITIALIZED_KEY = "profile_initialized"
        const val KEY_ALIAS = "jarvis_user_profile_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_PROFILE_CHARS = 4000

    }
}
