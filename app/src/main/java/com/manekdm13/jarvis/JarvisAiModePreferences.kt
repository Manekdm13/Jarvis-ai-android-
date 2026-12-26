package com.manekdm13.jarvis

import android.content.Context
import android.content.Intent

/**
 * One persisted AI mode shared by UI, speech, workers and background services.
 * Offline-only is a hard JARVIS network boundary, not just a chat-model choice.
 */
internal object JarvisAiModePreferences {
    const val PREFERENCES_NAME = "jarvis_settings"
    const val MODE_KEY = "jarvis_ai_mode"

    fun current(context: Context): AiMode {
        val preferences = context.applicationContext
            .getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)
        val storedResult = runCatching { preferences.getString(MODE_KEY, null) }
        // A missing preference is the first-install default. A present but
        // unreadable/unknown value is corruption and must never re-enable network.
        if (storedResult.isFailure) return AiMode.OFFLINE_ONLY
        val stored = storedResult.getOrNull() ?: return AiMode.AUTO
        return AiMode.values().firstOrNull { it.name == stored } ?: AiMode.OFFLINE_ONLY
    }

    fun isOfflineOnly(context: Context): Boolean =
        current(context) == AiMode.OFFLINE_ONLY

    fun allowsNetwork(context: Context): Boolean =
        current(context) != AiMode.OFFLINE_ONLY

    fun requireNetworkAllowed(context: Context, operation: String) {
        check(allowsNetwork(context)) {
            "$operation is unavailable in Offline-only mode. No JARVIS network request was started."
        }
    }

    /**
     * Serialize the final policy check and a short network-start critical section
     * against mode changes. Callers must not perform long-running network I/O in
     * this block; it exists for atomic request admission/enqueue only.
     */
    fun <T> withNetworkAllowed(context: Context, operation: String, block: () -> T): T =
        synchronized(MODE_LOCK) {
            requireNetworkAllowed(context, operation)
            block()
        }

    /**
     * Narrow exception for the model file download explicitly started by the
     * owner from Settings. This is the only JARVIS-owned network operation
     * admitted in Offline-only mode; callers must remain on that UI-only path.
     */
    fun <T> withOwnerInitiatedModelDownload(context: Context, block: () -> T): T =
        synchronized(MODE_LOCK) {
            check(context.applicationContext.packageName.isNotBlank()) {
                "The JARVIS application context is unavailable."
            }
            block()
        }

    fun save(context: Context, mode: AiMode) {
        val app = context.applicationContext
        synchronized(MODE_LOCK) {
            check(
                app.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)
                    .edit()
                    .putString(MODE_KEY, mode.name)
                    .commit()
            ) { "Could not save the JARVIS AI mode setting." }
        }
        // A running voice service must replace a network recognizer immediately
        // when the owner commits Offline-only mode.
        app.sendBroadcast(Intent(JarvisVoiceSessionService.ACTION_AI_MODE_CHANGED).setPackage(app.packageName))
    }

    private val MODE_LOCK = Any()
}
