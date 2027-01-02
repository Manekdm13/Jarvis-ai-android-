package com.manekdm13.jarvis

/** Network policy for speech that may contain user-private content. */
internal object SpeechPrivacyPolicy {
    /** Notification digests must remain local even when ordinary cloud AI is enabled. */
    fun mayUseCloudSpeech(isNotificationContent: Boolean, onlineAiAllowed: Boolean): Boolean =
        !isNotificationContent && onlineAiAllowed
}
