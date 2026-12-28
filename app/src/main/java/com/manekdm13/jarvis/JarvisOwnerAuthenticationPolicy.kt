package com.manekdm13.jarvis

/** Runtime gate for the Android per-use device-credential CryptoObject flow. */
internal object JarvisOwnerAuthenticationPolicy {
    const val MIN_SUPPORTED_API = 30
    const val AUTH_PER_USE_TIMEOUT_SECONDS = 0

    fun supportsDeviceCredentialCrypto(sdkInt: Int): Boolean =
        sdkInt >= MIN_SUPPORTED_API

    fun requireSupportedApi(sdkInt: Int) {
        check(supportsDeviceCredentialCrypto(sdkInt)) {
            "Owner approval signing requires Android 11 or later device-credential crypto support."
        }
    }
}
