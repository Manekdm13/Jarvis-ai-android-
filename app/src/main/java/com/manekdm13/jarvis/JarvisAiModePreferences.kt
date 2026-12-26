package com.manekdm13.jarvis

import android.content.Context
import android.content.Intent
import java.net.HttpURLConnection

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
     * Admit and establish a socket while serialized with Offline-only mode changes.
     * The connect timeout bounds this critical section; request bodies and response
     * reads must happen after this method returns, never under MODE_LOCK.
     */
    fun connectAdmittedNetworkRequest(
        context: Context,
        operation: String,
        connection: HttpURLConnection
    ) {
        withNetworkAllowed(context, operation) {
            connection.connect()
        }
    }

    /**
     * The sole Offline-only network exception. The owner admits this operation
     * by explicitly starting the model download from Settings. Validate every
     * redirect target here, but never hold MODE_LOCK while opening a socket:
     * connect() is blocking and can take up to the configured connection timeout.
     *
     * Once the owner-started download is admitted, it may finish across a later
     * mode change. All ordinary JARVIS network operations still use
     * withNetworkAllowed(), whose short admission section is serialized with save().
     * This helper cannot execute an arbitrary caller-supplied block and must not
     * be called by general network features.
     */
    fun connectOwnerInitiatedModelDownload(connection: HttpURLConnection) {
        require(JarvisLocalModelManager.isAllowedModelDownloadUrl(connection.url)) {
            "The Offline-only model-download exception is restricted to the pinned JARVIS artifact and approved Hugging Face CDN hosts."
        }
        connection.connect()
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
