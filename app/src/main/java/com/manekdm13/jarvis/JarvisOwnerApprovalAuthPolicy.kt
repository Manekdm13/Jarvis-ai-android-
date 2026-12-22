package com.manekdm13.jarvis

/**
 * Security policy for PIN/device-credential-only owner signing.
 *
 * Android exposes PIN, pattern, and password through DEVICE_CREDENTIAL.
 * It does not provide an API to force numeric PIN independently of the
 * secure lock-screen credential configured by the device owner.
 */
internal object JarvisOwnerApprovalAuthPolicy {
    const val MIN_SUPPORTED_API = 30
    const val DEVICE_CREDENTIAL_AUTHENTICATOR = 0x00008000

    fun deviceCredentialAuthenticator(sdkInt: Int): Int {
        require(sdkInt >= MIN_SUPPORTED_API) {
            "PIN-only owner approval requires Android 11 or later; biometric fallback is disabled."
        }
        return DEVICE_CREDENTIAL_AUTHENTICATOR
    }
}
