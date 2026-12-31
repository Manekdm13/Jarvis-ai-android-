package com.manekdm13.jarvis

import java.security.KeyStore
import javax.crypto.SecretKey

/** Shared fail-closed access to existing Android Keystore keys used to decrypt persisted data. */
internal object JarvisAndroidKeystore {
    fun requireExistingAesKey(alias: String): SecretKey {
        require(alias.isNotBlank()) { "A Keystore alias is required." }
        val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return keyStore.getKey(alias, null) as? SecretKey
            ?: throw IllegalStateException(
                "An encryption key required to open saved JARVIS data is missing. Existing ciphertext was preserved."
            )
    }
}
