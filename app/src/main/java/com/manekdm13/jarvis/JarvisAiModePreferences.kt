package com.manekdm13.jarvis

import android.content.Context
import android.content.Intent
import java.net.HttpURLConnection
import kotlinx.coroutines.DisposableHandle
import kotlinx.coroutines.InternalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive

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
        val stored = storedResult.getOrNull() ?: return AiMode.OFFLINE_ONLY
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
    @OptIn(InternalCoroutinesApi::class)
    fun connectAdmittedNetworkRequest(
        context: Context,
        operation: String,
        connection: HttpURLConnection,
        cancellationJob: Job? = null
    ) {
        synchronized(MODE_LOCK) {
            requireNetworkAllowed(context, operation)
            // Do not silently forward signed headers or request bodies across
            // origins. Any endpoint that needs redirects must validate each hop.
            connection.instanceFollowRedirects = false
            ACTIVE_NETWORK_CONNECTIONS[connection] = null
        }
        var cancellationHandle: DisposableHandle? = null
        try {
            cancellationHandle = cancellationJob?.invokeOnCompletion(
                onCancelling = true,
                invokeImmediately = true
            ) { cause ->
                // WorkManager cancellation must interrupt a synchronous connect or
                // response read immediately. Only this request is disconnected;
                // unrelated foreground and background requests remain untouched.
                if (cause != null) {
                    // Revoke admission as well as closing the socket. A caller
                    // paused immediately after connect() must fail its next
                    // pre-body admission check instead of writing to a stopped request.
                    synchronized(MODE_LOCK) {
                        ACTIVE_NETWORK_CONNECTIONS.remove(connection)
                    }
                    runCatching { connection.disconnect() }
                }
            }
            val retained = synchronized(MODE_LOCK) {
                if (ACTIVE_NETWORK_CONNECTIONS.containsKey(connection)) {
                    ACTIVE_NETWORK_CONNECTIONS[connection] = cancellationHandle
                    true
                } else {
                    false
                }
            }
            if (!retained) {
                cancellationHandle?.dispose()
                check(allowsNetwork(context)) {
                    "$operation was cancelled because Offline-only mode was enabled."
                }
                error("$operation was cancelled before its network request could start.")
            }
            cancellationJob?.ensureActive()
            val admittedBeforeConnect = synchronized(MODE_LOCK) {
                ACTIVE_NETWORK_CONNECTIONS.containsKey(connection) && allowsNetwork(context)
            }
            check(admittedBeforeConnect) {
                "$operation no longer has an active network admission. The request was cancelled or network access was revoked."
            }
            connection.connect()
            cancellationJob?.ensureActive()
            val stillAdmitted = synchronized(MODE_LOCK) {
                ACTIVE_NETWORK_CONNECTIONS.containsKey(connection) && allowsNetwork(context)
            }
            check(stillAdmitted) {
                "$operation no longer has an active network admission. The request was cancelled or network access was revoked."
            }
        } catch (error: Throwable) {
            val registeredHandle = synchronized(MODE_LOCK) {
                ACTIVE_NETWORK_CONNECTIONS.remove(connection)
            }
            (registeredHandle ?: cancellationHandle)?.dispose()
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
            check(allowsNetwork(context) && ACTIVE_NETWORK_CONNECTIONS.containsKey(connection)) {
                "$operation no longer has an active network admission. The request was cancelled or network access was revoked."
            }
        }
    }

    /** Remove a completed request from the active set and release its socket. */
    fun disconnectAdmittedNetworkRequest(connection: HttpURLConnection) {
        val cancellationHandle = synchronized(MODE_LOCK) {
            ACTIVE_NETWORK_CONNECTIONS.remove(connection)
        }
        cancellationHandle?.dispose()
        connection.disconnect()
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
                ACTIVE_NETWORK_CONNECTIONS.entries
                    .map { it.key to it.value }
                    .also { ACTIVE_NETWORK_CONNECTIONS.clear() }
            } else {
                emptyList()
            }
        }
        // Persist the hard boundary first, then close every already-admitted
        // JARVIS socket. This interrupts blocked response reads without holding
        // MODE_LOCK; subsequent requests fail admission after the commit.
        connectionsToCancel.forEach { (connection, cancellationHandle) ->
            cancellationHandle?.dispose()
            runCatching { connection.disconnect() }
        }
        // A running voice service must replace a network recognizer immediately
        // when the owner commits Offline-only mode.
        app.sendBroadcast(Intent(JarvisVoiceSessionService.ACTION_AI_MODE_CHANGED).setPackage(app.packageName))
    }

    private val MODE_LOCK = Any()
    private val ACTIVE_NETWORK_CONNECTIONS = mutableMapOf<HttpURLConnection, DisposableHandle?>()
}
