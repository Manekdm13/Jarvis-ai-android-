package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerApprovalAuthPolicyTest {
    @Test
    fun onlyDeviceCredentialIsAllowedOnSupportedAndroidVersions() {
        val allowed = JarvisOwnerApprovalAuthPolicy.deviceCredentialAuthenticator(30)
        assertEquals(0x00008000, allowed)
        assertFalse(allowed and 0x0000000f != 0)
    }

    @Test
    fun unsupportedAndroidVersionsFailClosedInsteadOfFallingBackToBiometrics() {
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalAuthPolicy.deviceCredentialAuthenticator(29)
        }
        assertThrows(IllegalArgumentException::class.java) {
            JarvisOwnerApprovalAuthPolicy.deviceCredentialAuthenticator(26)
        }
    }
}
