package com.manekdm13.jarvis

import android.hardware.biometrics.BiometricManager
import android.security.keystore.KeyProperties
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assert.assertThrows
import org.junit.Test

class JarvisOwnerApprovalAuthPolicyTest {
    @Test
    fun promptAllowsOnlyDeviceCredentialOnSupportedAndroidVersions() {
        val allowed = JarvisOwnerApprovalAuthPolicy.deviceCredentialAuthenticator(30)
        assertEquals(BiometricManager.Authenticators.DEVICE_CREDENTIAL, allowed)
        assertFalse(allowed and BiometricManager.Authenticators.BIOMETRIC_STRONG != 0)
        assertFalse(allowed and BiometricManager.Authenticators.BIOMETRIC_WEAK != 0)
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

    @Test
    fun keyMustRequirePerUseDeviceCredentialAuthentication() {
        assertTrue(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, true, KeyProperties.AUTH_DEVICE_CREDENTIAL, -1, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, false, KeyProperties.AUTH_DEVICE_CREDENTIAL, -1, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, true, KeyProperties.AUTH_BIOMETRIC_STRONG, -1, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, true, KeyProperties.AUTH_DEVICE_CREDENTIAL or KeyProperties.AUTH_BIOMETRIC_STRONG, -1, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, true, KeyProperties.AUTH_DEVICE_CREDENTIAL, 30, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            29, true, KeyProperties.AUTH_DEVICE_CREDENTIAL, -1, true
        ))
        assertFalse(JarvisOwnerApprovalAuthPolicy.isDeviceCredentialPerUseKey(
            30, true, KeyProperties.AUTH_DEVICE_CREDENTIAL, -1, false
        ))
    }
}
