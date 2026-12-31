package com.manekdm13.jarvis

import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.Engine
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.sync.Mutex
import java.util.concurrent.Executors

/**
 * Serializes ownership across Activity recreation. A provider is a UI lifecycle
 * lease; the native engine belongs to the process and survives screen recreation.
 */
internal class LiteRtLmProviderLeaseRegistry {
    private val lock = Any()
    private var activeProviders = 0
    private var shutdownPending = false
    private var shutdownInProgress = false
    private var shutdownCompletion: CompletableDeferred<Unit>? = null

    fun acquire(): Lease = synchronized(lock) {
        // Acquiring a UI lease is non-blocking. The provider suspends before native
        // use if a previous generation is still closing its Engine.
        activeProviders++
        Lease(this)
    }

    fun isShutdownInProgress(): Boolean = synchronized(lock) { shutdownInProgress }

    private suspend fun awaitReady(lease: Lease) {
        check(!lease.isReleased) { "This local AI provider lifecycle has been shut down." }
        val completion = synchronized(lock) { shutdownCompletion }
        completion?.await()
        check(!lease.isReleased) { "This local AI provider lifecycle has been shut down." }
    }

    private fun release(lease: Lease): Boolean = synchronized(lock) {
        if (lease.released) return@synchronized false
        lease.released = true
        check(activeProviders > 0) { "LiteRT provider lease count became inconsistent." }
        activeProviders--
        activeProviders == 0
    }

    private fun beginShutdown(lease: Lease): ShutdownPermit? = synchronized(lock) {
        if (lease.released) return@synchronized null
        lease.released = true
        check(activeProviders > 0) { "LiteRT provider lease count became inconsistent." }
        activeProviders--
        if (activeProviders != 0 || shutdownPending || shutdownInProgress) {
            return@synchronized null
        }
        shutdownPending = true
        ShutdownPermit(this)
    }

    private fun commitShutdown(): Boolean = synchronized(lock) {
        if (!shutdownPending || shutdownInProgress) return@synchronized false
        shutdownPending = false
        if (activeProviders != 0) return@synchronized false
        shutdownInProgress = true
        shutdownCompletion = CompletableDeferred()
        true
    }

    private fun finishShutdown(committed: Boolean) {
        val completion = synchronized(lock) {
            if (committed) {
                check(shutdownInProgress) { "LiteRT shutdown permit state became inconsistent." }
                shutdownInProgress = false
                shutdownCompletion.also { shutdownCompletion = null }
            } else {
                shutdownPending = false
                null
            }
        }
        completion?.complete(Unit)
    }

    class Lease internal constructor(private val registry: LiteRtLmProviderLeaseRegistry) {
        internal var released = false
        fun release(): Boolean = registry.release(this)
        fun beginShutdown(): ShutdownPermit? = registry.beginShutdown(this)
        suspend fun awaitReady() = registry.awaitReady(this)
        val isReleased: Boolean get() = synchronized(registry.lock) { released }
    }

    class ShutdownPermit internal constructor(private val registry: LiteRtLmProviderLeaseRegistry) {
        private var attempted = false
        private var committed = false
        private var finished = false

        @Synchronized
        fun commit(): Boolean {
            if (finished) return false
            if (!attempted) {
                attempted = true
                committed = registry.commitShutdown()
            }
            return committed
        }

        @Synchronized
        fun finish() {
            if (finished) return
            finished = true
            registry.finishShutdown(committed)
        }
    }
}

internal object LiteRtLmProcessRuntime {
    /** All native Engine/Conversation operations run on this one process-wide thread. */
    val dispatcher = Executors.newSingleThreadExecutor { task ->
        Thread(task, "jarvis-litert-native").apply { isDaemon = true }
    }.asCoroutineDispatcher()
    val cancellationScope = CoroutineScope(SupervisorJob() + dispatcher)
    val operationLock = Mutex()
    val providerLeases = LiteRtLmProviderLeaseRegistry()

    @Volatile var engine: Engine? = null
    @Volatile var engineModelPath: String? = null
    @Volatile var activeConversation: Conversation? = null
    @Volatile var pendingConversation: Conversation? = null
    @Volatile var pendingConversationCompletion: CompletableDeferred<Unit>? = null
    @Volatile var nativeStreamActive: Boolean = false
    @Volatile var nativeRuntimePoisoned: Boolean = false
    @Volatile var modelIntegrityVerified: Boolean = false
    @Volatile var currentStatus: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED
}
