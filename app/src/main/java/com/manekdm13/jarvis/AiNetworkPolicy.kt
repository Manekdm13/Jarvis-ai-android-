package com.manekdm13.jarvis

internal object AiNetworkPolicy {
    fun isOnlineAiAllowed(mode: String?): Boolean = mode == null || mode == "AUTO" || mode == "ONLINE_ONLY"

    fun requireOnlineAiEnabled(mode: String?) {
        check(isOnlineAiAllowed(mode)) {
            "Online AI, web research, and cloud speech are disabled while Offline-only mode is active."
        }
    }

    /** Local inference is unavailable only when the owner explicitly selects Online-only. */
    fun isLocalAiAllowed(mode: String?): Boolean = mode != "ONLINE_ONLY"

    fun requireLocalAiEnabled(mode: String?) {
        check(isLocalAiAllowed(mode)) {
            "Local AI is disabled while Online-only mode is active."
        }
    }
}
