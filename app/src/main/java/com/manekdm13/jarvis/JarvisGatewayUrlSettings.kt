package com.manekdm13.jarvis

import android.content.SharedPreferences

/** Resolves the app's saved gateway while migrating only the known legacy built-in URL. */
internal object JarvisGatewayUrlSettings {
    private const val PREFERENCES_KEY = "ai_gateway_url"
    private const val LEGACY_DEFAULT = "https://jarvis-ai-gateway.juttfaizan794.workers.dev"

    fun resolve(
        preferences: SharedPreferences,
        releaseDefaultUrl: String,
    ): String {
        require(releaseDefaultUrl.startsWith("https://")) {
            "JARVIS default gateway URL must use HTTPS."
        }
        val saved = preferences.getString(PREFERENCES_KEY, null)?.trim()
        if (saved == LEGACY_DEFAULT && releaseDefaultUrl != LEGACY_DEFAULT) {
            check(preferences.edit().putString(PREFERENCES_KEY, releaseDefaultUrl).commit()) {
                "Could not migrate the legacy JARVIS gateway URL to the verified release gateway."
            }
            return releaseDefaultUrl
        }
        return saved?.takeIf { it.startsWith("https://") } ?: releaseDefaultUrl
    }
}
