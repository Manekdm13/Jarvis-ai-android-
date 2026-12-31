package com.manekdm13.jarvis

internal object AiNetworkPolicy {
    fun isOnlineAiAllowed(mode: String?): Boolean = mode == null || mode == "AUTO" || mode == "ONLINE_ONLY"

    fun requireOnlineAiEnabled(mode: String?) {
        check(isOnlineAiAllowed(mode)) {
            "Online AI, web research, and cloud speech are disabled while Offline-only mode is active."
        }
    }

    /** Unknown policy values fail closed instead of silently enabling local inference. */
    fun isLocalAiAllowed(mode: String?): Boolean =
        mode == null || mode == "AUTO" || mode == "OFFLINE_ONLY"

    fun requireLocalAiEnabled(mode: String?) {
        check(isLocalAiAllowed(mode)) {
            "Local AI is disabled while Online-only mode is active."
        }
    }
}
