package com.manekdm13.jarvis

import android.content.SharedPreferences

internal object AiNetworkPolicy {
    /** Missing mode keeps the legacy AUTO default; malformed stored types fail closed. */
    fun readMode(preferences: SharedPreferences): String? {
        if (!preferences.contains("ai_mode")) return null
        return preferences.all["ai_mode"] as? String ?: "INVALID"
    }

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
