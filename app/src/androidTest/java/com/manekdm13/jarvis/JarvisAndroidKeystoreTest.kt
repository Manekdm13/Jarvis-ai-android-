package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test
import java.security.KeyStore
import java.util.UUID

class JarvisAndroidKeystoreTest {
    @Test
    fun decryptLookupNeverCreatesAMissingKey() {
        val alias = "jarvis_missing_key_" + UUID.randomUUID().toString().replace("-", "")
        try {
            assertThrows(IllegalStateException::class.java) {
                JarvisAndroidKeystore.requireExistingAesKey(alias)
            }
            val keyStore = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            assertFalse(keyStore.containsAlias(alias))
        } finally {
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.deleteEntry(alias)
        }
    }
}
