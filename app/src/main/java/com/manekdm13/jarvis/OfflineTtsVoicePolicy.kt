package com.manekdm13.jarvis

/** Strict allowlist for Android TTS voices used while JARVIS Offline-only mode is active. */
internal object OfflineTtsVoicePolicy {
    fun isAllowed(isNetworkConnectionRequired: Boolean, language: String?): Boolean =
        !isNetworkConnectionRequired && (language == "en" || language == "ur")

    fun preferredLanguage(text: String): String =
        if (text.any { it in '\u0600'..'\u06FF' }) "ur" else "en"
}
