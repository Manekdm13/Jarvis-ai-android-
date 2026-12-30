package com.manekdm13.jarvis

internal object VoiceRecognitionPolicy {
    fun mustUseOnDeviceRecognizer(aiMode: String?): Boolean =
        aiMode == "OFFLINE_ONLY" || (aiMode != null && aiMode != "AUTO" && aiMode != "ONLINE_ONLY")

    fun shouldUseOnDeviceRecognizer(aiMode: String?, sdkInt: Int, available: Boolean): Boolean {
        if (mustUseOnDeviceRecognizer(aiMode)) {
            check(sdkInt >= 31 && available) {
                "Offline-only voice requires an available Android on-device speech recognizer. No network recognizer will be used."
            }
            return true
        }
        return sdkInt >= 31 && available
    }
}
