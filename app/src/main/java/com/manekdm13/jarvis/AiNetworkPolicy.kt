package com.manekdm13.jarvis

internal object AiNetworkPolicy {
    fun isOnlineAiAllowed(mode: String?): Boolean = mode != "OFFLINE_ONLY"

    fun requireOnlineAiEnabled(mode: String?) {
        check(isOnlineAiAllowed(mode)) {
            "Online AI, web research, and cloud speech are disabled while Offline-only mode is active."
        }
    }
}
