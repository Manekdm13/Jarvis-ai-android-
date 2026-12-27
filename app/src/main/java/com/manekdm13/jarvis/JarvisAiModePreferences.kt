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
     * Serialize a bounded, non-socket side effect (currently DownloadManager
     * enqueue) with mode changes. Never perform network I/O or wait for a response
     * in this block; ordinary sockets use connectAdmittedNetworkRequest().
     */
    fun <T> withNetworkAllowed(context: Context, operation: String, block: () -> T): T =
        synchronized(MODE_LOCK) {
            requireNetworkAllowed(context, operation)
            block()
        }

    /**
     * Atomically admit and register a request, then perform blocking socket I/O
     * without MODE_LOCK. Offline-only commits first and disconnects every registered
     * request; a request cancelled during connect is rejected before its caller can
     * write a body or consume a response.
     *
     * Admission is the linearization point: a request admitted while online is an
     * in-flight request which Offline-only may cancel. No request can be admitted
     * after the Offline-only preference commit.
     */
    fun connectAdmittedNetworkRequest(
        context: Context,
        operation: String,
        connection: HttpURLConnection
    ) {
        synchronized(MODE_LOCK) {
            requireNetworkAllowed(context, operation)
            // Do not silently forward signed headers or request bodies across
            // origins. Any endpoint that needs redirects must validate each hop.
            connection.instanceFollowRedirects = false
            ACTIVE_NETWORK_CONNECTIONS.add(connection)
        }
        try {
            connection.connect()
            val stillAdmitted = synchronized(MODE_LOCK) {
                ACTIVE_NETWORK_CONNECTIONS.contains(connection) && allowsNetwork(context)
            }
            check(stillAdmitted) {
                "$operation was cancelled because Offline-only mode was enabled."
            }
        } catch (error: Throwable) {
            synchronized(MODE_LOCK) {
                ACTIVE_NETWORK_CONNECTIONS.remove(connection)
            }
            runCatching { connection.disconnect() }
            throw error
        }
    }

    /**
     * Recheck the lease immediately before a request body or response operation.
     * This prevents a caller which was paused after connect() from resuming useful
     * I/O after Offline-only has revoked its registered connection.
     */
    fun requireNetworkRequestAdmitted(
        context: Context,
        operation: String,
        connection: HttpURLConnection
    ) {
        synchronized(MODE_LOCK) {
            check(allowsNetwork(context) && ACTIVE_NETWORK_CONNECTIONS.contains(connection)) {
                "$operation was cancelled because Offline-only mode was enabled."
            }
        }
    }

    /** Remove a completed request from the active set and release its socket. */
    fun disconnectAdmittedNetworkRequest(connection: HttpURLConnection) {
        synchronized(MODE_LOCK) {
            ACTIVE_NETWORK_CONNECTIONS.remove(connection)
        }
        connection.disconnect()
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
        val connectionsToCancel = synchronized(MODE_LOCK) {
            check(
                app.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)
                    .edit()
                    .putString(MODE_KEY, mode.name)
                    .commit()
            ) { "Could not save the JARVIS AI mode setting." }
            if (mode == AiMode.OFFLINE_ONLY) {
                ACTIVE_NETWORK_CONNECTIONS.toList().also { ACTIVE_NETWORK_CONNECTIONS.clear() }
            } else {
                emptyList()
            }
        }
        // Persist the hard boundary first, then close every already-admitted
        // JARVIS socket. This interrupts blocked response reads without holding
        // MODE_LOCK; subsequent requests fail admission after the commit.
        connectionsToCancel.forEach { connection ->
            runCatching { connection.disconnect() }
        }
        // A running voice service must replace a network recognizer immediately
        // when the owner commits Offline-only mode.
        app.sendBroadcast(Intent(JarvisVoiceSessionService.ACTION_AI_MODE_CHANGED).setPackage(app.packageName))
    }

    private val MODE_LOCK = Any()
    private val ACTIVE_NETWORK_CONNECTIONS = mutableSetOf<HttpURLConnection>()
}
