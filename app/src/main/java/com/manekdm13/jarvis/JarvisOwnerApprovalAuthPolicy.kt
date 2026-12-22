package com.manekdm13.jarvis

import android.hardware.biometrics.BiometricManager
import android.security.keystore.KeyProperties

/**
 * Security policy for device-credential-only owner signing.
 *
 * Android's DEVICE_CREDENTIAL includes the configured PIN, pattern, or password.
 * Android does not expose an API for an app to force a numeric PIN specifically.
 */
internal object JarvisOwnerApprovalAuthPolicy {
    const val MIN_SUPPORTED_API = 30

    fun deviceCredentialAuthenticator(sdkInt: Int): Int {
        require(sdkInt >= MIN_SUPPORTED_API) {
            "Device-credential owner approval requires Android 11 or later; biometric fallback is disabled."
        }
        return BiometricManager.Authenticators.DEVICE_CREDENTIAL
    }

    fun isDeviceCredentialPerUseKey(
        sdkInt: Int,
        userAuthenticationRequired: Boolean,
        userAuthenticationType: Int,
        validityDurationSeconds: Int,
        authenticationEnforcedBySecureHardware: Boolean
    ): Boolean =
        sdkInt >= MIN_SUPPORTED_API &&
            userAuthenticationRequired &&
            userAuthenticationType == KeyProperties.AUTH_DEVICE_CREDENTIAL &&
            validityDurationSeconds == -1 &&
            authenticationEnforcedBySecureHardware
}
