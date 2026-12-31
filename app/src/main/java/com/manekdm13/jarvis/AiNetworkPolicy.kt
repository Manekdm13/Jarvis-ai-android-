package com.manekdm13.jarvis

internal object AiNetworkPolicy {
    fun isOnlineAiAllowed(mode: String?): Boolean = mode == null || mode == "AUTO" || mode == "ONLINE_ONLY"

    fun requireOnlineAiEnabled(mode: String?) {
        check(isOnlineAiAllowed(mode)) {
            "Online AI, web research, and cloud speech are disabled while Offline-only mode is active."
        }
    }
}
