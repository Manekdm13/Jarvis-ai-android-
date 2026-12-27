package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerAuthenticationPolicyTest {
    @Test
    fun deviceCredentialCryptoRequiresAndroid11OrNewer() {
        assertFalse(JarvisOwnerAuthenticationPolicy.supportsDeviceCredentialCrypto(29))
        assertTrue(JarvisOwnerAuthenticationPolicy.supportsDeviceCredentialCrypto(30))
        assertTrue(JarvisOwnerAuthenticationPolicy.supportsDeviceCredentialCrypto(35))
        assertThrows(IllegalStateException::class.java) {
            JarvisOwnerAuthenticationPolicy.requireSupportedApi(29)
        }
    }

    @Test
    fun ownerSigningUsesPerOperationAuthenticationWithoutAReuseWindow() {
        assertEquals(0, JarvisOwnerAuthenticationPolicy.AUTH_PER_USE_TIMEOUT_SECONDS)
    }
}
