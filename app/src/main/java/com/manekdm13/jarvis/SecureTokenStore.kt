package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

internal object SecureTokenStore {
    private const val PREFS = "jarvis_secure_settings"
    private const val TOKEN = "gateway_token"
    private const val KEY_ALIAS = "jarvis_gateway_token_key"
    private const val TRANSFORMATION = "AES/GCM/NoPadding"
    private const val IV_LENGTH = 12
    private const val TAG_LENGTH_BITS = 128

    fun save(
        context: Context,
        value: String,
        preferencesName: String = PREFS,
        keyAlias: String = KEY_ALIAS,
    ) {
        val prefs = (context.applicationContext ?: context).getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        if (value.isBlank()) {
            check(prefs.edit().remove(TOKEN).commit()) { "Could not clear the saved gateway token." }
            return
        }
        // A replacement must not destroy an existing token if its Keystore key
        // is missing or the ciphertext is corrupt. Clear explicitly to recover.
        if (prefs.contains(TOKEN)) {
            decrypt(prefs.readStringPreservingType(TOKEN, null) ?: error("Stored gateway token is missing."), keyAlias)
        }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey(keyAlias))
        val encrypted = cipher.doFinal(value.toByteArray(Charsets.UTF_8))
        check(prefs.edit().putString(TOKEN, Base64.encodeToString(cipher.iv + encrypted, Base64.NO_WRAP)).commit()) {
            "Could not save the encrypted gateway token."
        }
    }

    fun load(
        context: Context,
        preferencesName: String = PREFS,
        keyAlias: String = KEY_ALIAS,
    ): String {
        val prefs = (context.applicationContext ?: context).getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        val packed = prefs.readStringPreservingType(TOKEN, null) ?: return ""
        return decrypt(packed, keyAlias)
    }

    fun clear(context: Context, preferencesName: String = PREFS) {
        val prefs = (context.applicationContext ?: context).getSharedPreferences(preferencesName, Context.MODE_PRIVATE)
        check(prefs.edit().remove(TOKEN).commit()) { "Could not clear the saved gateway token." }
    }

    private fun decrypt(encoded: String, keyAlias: String): String {
        val bytes = Base64.decode(encoded, Base64.NO_WRAP)
        require(bytes.size > IV_LENGTH) { "Stored gateway token is incomplete." }
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(
            Cipher.DECRYPT_MODE,
            JarvisAndroidKeystore.requireExistingAesKey(keyAlias),
            GCMParameterSpec(TAG_LENGTH_BITS, bytes.copyOfRange(0, IV_LENGTH))
        )
        return String(cipher.doFinal(bytes.copyOfRange(IV_LENGTH, bytes.size)), Charsets.UTF_8)
    }

    private fun getOrCreateKey(keyAlias: String): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        (store.getKey(keyAlias, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore")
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
}
