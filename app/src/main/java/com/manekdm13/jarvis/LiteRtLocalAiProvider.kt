package com.manekdm13.jarvis

import android.app.ActivityManager
import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Channel
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.ExperimentalApi
import com.google.ai.edge.litertlm.ExperimentalFlags
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.MessageCallback
import com.google.ai.edge.litertlm.Role
import com.google.ai.edge.litertlm.ThinkingConfig
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withTimeoutOrNull
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.asCoroutineDispatcher
import java.io.File
import java.util.concurrent.Executors
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException

internal object LiteRtLmInferenceThread {
    // Every LiteRT native operation is confined to one process-wide thread.
    val dispatcher = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "jarvis-litertlm-native").apply { isDaemon = true }
    }.asCoroutineDispatcher()
}

/**
 * One process-wide owner for LiteRT-LM. UI/Activity lifecycles can create
 * multiple provider objects; they must still share one Engine, conversation,
 * cancellation state and lock. Provider leases ensure a disposed Activity
 * cannot close an engine still owned by its replacement.
 */
internal class LiteRtLmProviderLeaseRegistry {
    private val lock = Any()
    private var activeProviders = 0
    private var shutdownPending = false
    private var shutdownInProgress = false

    fun acquire(): Lease = synchronized(lock) {
        activeProviders++
        Lease(this)
    }

    val hasActiveProviders: Boolean
        get() = synchronized(lock) { activeProviders > 0 }

    val isShutdownInProgress: Boolean
        get() = synchronized(lock) { shutdownInProgress }

    private fun isReleased(lease: Lease): Boolean = synchronized(lock) { lease.released }

    private fun decrement(lease: Lease): Boolean {
        if (lease.released) return false
        lease.released = true
        check(activeProviders > 0) { "LiteRT provider lease count became inconsistent." }
        activeProviders--
        return activeProviders == 0
    }

    private fun release(lease: Lease): Boolean = synchronized(lock) { decrement(lease) }

    /**
     * Reserves a possible final shutdown. A replacement lease acquired before
     * commit invalidates the reservation; one acquired after commit belongs to
     * the next runtime generation and is serialized by the process operation lock.
     */
    private fun beginShutdown(lease: Lease): ShutdownPermit? = synchronized(lock) {
        if (!decrement(lease)) return@synchronized null
        if (shutdownPending || shutdownInProgress) return@synchronized null
        shutdownPending = true
        ShutdownPermit(this)
    }

    private fun commitShutdown(): Boolean = synchronized(lock) {
        if (!shutdownPending || shutdownInProgress) return@synchronized false
        shutdownPending = false
        if (activeProviders != 0) return@synchronized false
        shutdownInProgress = true
        true
    }

    private fun finishShutdown(attempted: Boolean, committed: Boolean) = synchronized(lock) {
        if (committed) {
            check(shutdownInProgress) { "LiteRT shutdown permit state became inconsistent." }
            shutdownInProgress = false
        } else if (!attempted) {
            // Cancellation before commit must not leave the registry permanently reserved.
            shutdownPending = false
        }
    }

    class Lease internal constructor(private val registry: LiteRtLmProviderLeaseRegistry) {
        // Accessed only while holding the registry lock.
        internal var released: Boolean = false

        val isReleased: Boolean
            get() = registry.isReleased(this)

        /** Returns true only for the final live lease; repeated release is harmless. */
        fun release(): Boolean = registry.release(this)

        fun beginShutdown(): ShutdownPermit? = registry.beginShutdown(this)
    }

    class ShutdownPermit internal constructor(private val registry: LiteRtLmProviderLeaseRegistry) {
        private val stateLock = Any()
        private var attempted = false
        private var committed = false
        private var finished = false

        /** Commit only after the shared native-operation lock has been acquired. */
        fun commit(): Boolean = synchronized(stateLock) {
            if (finished) return@synchronized false
            if (!attempted) {
                attempted = true
                committed = registry.commitShutdown()
            }
            committed
        }

        fun finish() = synchronized(stateLock) {
            if (finished) return@synchronized
            finished = true
            registry.finishShutdown(attempted, committed)
        }
    }
}

/**
 * A native close failure makes the old handle unsafe to reuse. Detach the
 * process-wide reference before calling native close, and poison the runtime
 * if cleanup cannot be confirmed.
 */
internal object LiteRtNativeResourceClosePolicy {
    fun <T : Any> detachBeforeClose(
        resource: T?,
        detach: () -> Unit,
        close: (T) -> Unit,
        onFailure: (Throwable) -> Unit
    ) {
        val current = resource ?: return
        detach()
        try {
            close(current)
        } catch (error: Throwable) {
            onFailure(error)
            throw error
        }
    }
}

@OptIn(ExperimentalApi::class)
internal object LiteRtLmProcessRuntime {
    val operationLock = Mutex()
    val providerLeases = LiteRtLmProviderLeaseRegistry()

    @Volatile var engine: Engine? = null
    @Volatile var engineModelPath: String? = null
    @Volatile var activeBackend: String? = null
    @Volatile var nativeRuntimePoisoned: Boolean = false
    @Volatile var currentStatus: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED
    @Volatile var modelIntegrityVerified: Boolean = false
    @Volatile var latestDecodedTokenCount: Int? = null
    @Volatile var nativeStreamActive: Boolean = false
    @Volatile var nativeStreamProducedContent: Boolean = false
    @Volatile var pendingConversation: Conversation? = null
    @Volatile var pendingConversationCompletion: CompletableDeferred<Unit>? = null
}

/**
 * Native on-device conversational model provider.
 *
 * LiteRT-LM owns inference in Kotlin/native code. Python remains the bounded
 * local tools/orchestration runtime; it is deliberately not used to run LLM
 * inference. This provider tries the Adreno/OpenCL GPU path first, then falls
 * back to CPU only when Android reports enough physical memory headroom.
 */
@OptIn(ExperimentalApi::class)
internal class LiteRtLocalAiProvider(context: Context) : LocalAiProvider {
    private val appContext = context.applicationContext
    private val providerLease = LiteRtLmProcessRuntime.providerLeases.acquire()
    private val lock = LiteRtLmProcessRuntime.operationLock
    private val inferenceDispatcher = LiteRtLmInferenceThread.dispatcher

    // Delegate all provider state to the process-wide native runtime.
    private var engine: Engine?
        get() = LiteRtLmProcessRuntime.engine
        set(value) { LiteRtLmProcessRuntime.engine = value }
    private var activeBackend: String?
        get() = LiteRtLmProcessRuntime.activeBackend
        set(value) { LiteRtLmProcessRuntime.activeBackend = value }
    private var currentStatus: LocalModelStatus
        get() = LiteRtLmProcessRuntime.currentStatus
        set(value) { LiteRtLmProcessRuntime.currentStatus = value }
    private var modelIntegrityVerified: Boolean
        get() = LiteRtLmProcessRuntime.modelIntegrityVerified
        set(value) { LiteRtLmProcessRuntime.modelIntegrityVerified = value }
    private var latestDecodedTokenCount: Int?
        get() = LiteRtLmProcessRuntime.latestDecodedTokenCount
        set(value) { LiteRtLmProcessRuntime.latestDecodedTokenCount = value }
    private var nativeStreamActive: Boolean
        get() = LiteRtLmProcessRuntime.nativeStreamActive
        set(value) { LiteRtLmProcessRuntime.nativeStreamActive = value }
    private var nativeStreamProducedContent: Boolean
        get() = LiteRtLmProcessRuntime.nativeStreamProducedContent
        set(value) { LiteRtLmProcessRuntime.nativeStreamProducedContent = value }
    private var pendingConversation: Conversation?
        get() = LiteRtLmProcessRuntime.pendingConversation
        set(value) { LiteRtLmProcessRuntime.pendingConversation = value }
    private var pendingConversationCompletion: CompletableDeferred<Unit>?
        get() = LiteRtLmProcessRuntime.pendingConversationCompletion
        set(value) { LiteRtLmProcessRuntime.pendingConversationCompletion = value }

    override val status: LocalModelStatus
        get() = if (LiteRtLmProcessRuntime.nativeRuntimePoisoned) {
            LocalModelStatus.FAILED
        } else {
            JarvisLocalModelPolicy.effectiveStatus(
                current = currentStatus,
                modelInstalled = JarvisLocalModelManager.isInstalled(appContext),
                modelIntegrityVerified = modelIntegrityVerified
            )
        }

    fun isModelInstalled(): Boolean = JarvisLocalModelManager.isInstalled(appContext)

    fun backendDescription(): String = activeBackend ?: "Not loaded"

    /** Number of tokens decoded by the latest completed local turn, when available. */
    fun lastDecodedTokenCountForDiagnostics(): Int? = latestDecodedTokenCount

    /** True only while LiteRT-LM's native streaming callback is awaiting its terminal event. */
    fun isNativeInferenceActiveForDiagnostics(): Boolean = nativeStreamActive

    /** True after the current native stream has emitted at least one model-content chunk. */
    fun hasNativeInferenceProducedContentForDiagnostics(): Boolean = nativeStreamProducedContent

    suspend fun installModel(onProgress: (JarvisLocalModelManager.Progress) -> Unit = {}): File {
        check(!providerLease.isReleased) { "This LiteRT provider lifecycle has already been shut down." }
        lock.withLock {
            // A Settings download can be queued immediately before Activity disposal.
            // Recheck under the shared runtime lock so a released provider cannot
            // begin a new model transfer after its replacement has taken ownership.
            check(!providerLease.isReleased) { "This LiteRT provider lifecycle has already been shut down." }
            check(!LiteRtLmProcessRuntime.nativeRuntimePoisoned) {
                "The native inference runtime could not confirm engine cleanup. Restart JARVIS before using the offline model again."
            }
            check(engine == null) { "Close the local model before replacing its model file." }
            modelIntegrityVerified = false
            currentStatus = LocalModelStatus.DOWNLOADING
            try {
                val file = JarvisLocalModelManager.download(appContext, onProgress)
                // download() returns only after an exact size + pinned SHA-256 pass.
                modelIntegrityVerified = true
                currentStatus = LocalModelStatus.READY
                return file
            } catch (cancelled: CancellationException) {
                // A size-matching file may still be corrupt. Keep the repair path
                // available; a subsequent retry will hash-check and reuse a valid file.
                currentStatus = if (JarvisLocalModelManager.isInstalled(appContext)) {
                    LocalModelStatus.FAILED
                } else {
                    LocalModelStatus.NOT_DOWNLOADED
                }
                throw cancelled
            } catch (error: Throwable) {
                // Keep the status recoverable even for native/runtime errors. The
                // next explicit attempt still re-checks the full artifact hash.
                currentStatus = if (JarvisLocalModelManager.isInstalled(appContext)) {
                    LocalModelStatus.FAILED
                } else {
                    LocalModelStatus.NOT_DOWNLOADED
                }
                throw error
            }
        }
    }

    override suspend fun generate(prompt: String): String {
        check(!providerLease.isReleased) { "This LiteRT provider lifecycle has already been shut down." }
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        require(prompt.length <= MAX_PROMPT_CHARS) {
            "The offline prompt is too long. Start a shorter request or reduce the conversation context."
        }

        return lock.withLock {
            // A request can pass the fast check above and then wait behind shutdown.
            // Recheck after acquiring the shared lock so a disposed provider cannot
            // recreate the native engine after its final lease was released.
            check(!providerLease.isReleased) { "This LiteRT provider lifecycle has already been shut down." }
            check(!LiteRtLmProcessRuntime.nativeRuntimePoisoned) {
                "The native inference runtime could not confirm engine cleanup. Restart JARVIS before using the offline model again."
            }
            currentStatus = if (engine == null) LocalModelStatus.LOADING else LocalModelStatus.BUSY
            try {
                val answer = withContext(inferenceDispatcher) {
                    closeCompletedPendingConversation()
                    // An isolated test context can point at a different private model path.
                    // Close only the idle process-owned engine before switching paths.
                    val requestedModelPath = JarvisLocalModelManager.modelFile(appContext).absolutePath
                    if (engine != null && LiteRtLmProcessRuntime.engineModelPath != requestedModelPath) {
                        detachAndCloseEngine(checkNotNull(engine))
                        modelIntegrityVerified = false
                    }
                    // Hash the 1.75 GB model once per process, not before every chat turn.
                    val modelFile = if (engine == null) {
                        JarvisLocalModelManager.verifyInstalled(appContext).also {
                            // Retry after a native inference error is safe only
                            // after the installed artifact passed its pinned hash.
                            modelIntegrityVerified = true
                        }
                    } else {
                        JarvisLocalModelManager.modelFile(appContext)
                    }
                    val activeEngine = engine ?: createEngine(modelFile).also {
                        engine = it
                        LiteRtLmProcessRuntime.engineModelPath = modelFile.absolutePath
                    }
                    currentStatus = LocalModelStatus.BUSY

                    try {
                        runConversation(activeEngine, prompt)
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (responseRejected: IncompleteLocalModelResponseException) {
                        // An incomplete answer is a response-quality failure, not
                        // evidence that the GPU backend is unhealthy. Do not rerun
                        // the same turn automatically on CPU.
                        throw responseRejected
                    } catch (gpuFailure: OutOfMemoryError) {
                        retryCpuAfterGpuFailure(activeEngine, modelFile, prompt, gpuFailure)
                    } catch (gpuFailure: LinkageError) {
                        retryCpuAfterGpuFailure(activeEngine, modelFile, prompt, gpuFailure)
                    } catch (gpuFailure: Exception) {
                        retryCpuAfterGpuFailure(activeEngine, modelFile, prompt, gpuFailure)
                    }
                }
                currentStatus = LocalModelStatus.READY
                answer
            } catch (cancelled: CancellationException) {
                currentStatus = when {
                    engine != null && pendingConversation == null -> LocalModelStatus.READY
                    JarvisLocalModelManager.isInstalled(appContext) && !modelIntegrityVerified ->
                        LocalModelStatus.VERIFICATION_REQUIRED
                    else -> LocalModelStatus.FAILED
                }
                throw cancelled
            } catch (error: OutOfMemoryError) {
                currentStatus = LocalModelStatus.FAILED
                throw IllegalStateException(
                    "Android ran out of memory while running the offline model. Close memory-heavy apps and try again; no phone action was performed.",
                    error
                )
            } catch (error: LinkageError) {
                currentStatus = LocalModelStatus.FAILED
                throw IllegalStateException(
                    "The local inference runtime could not load a required native library on this device. No phone action was performed.",
                    error
                )
            } catch (error: Exception) {
                currentStatus = if (engine != null) LocalModelStatus.READY else LocalModelStatus.FAILED
                throw error
            } catch (error: Error) {
                currentStatus = LocalModelStatus.FAILED
                throw error
            }
        }
    }

    private suspend fun retryCpuAfterGpuFailure(
        gpuEngine: Engine,
        modelFile: File,
        prompt: String,
        gpuFailure: Throwable
    ): String {
        if (activeBackend != GPU_BACKEND) throw gpuFailure

        // Detach first. If native close fails, never reuse the uncertain GPU
        // handle or start a CPU engine beside native resources that may still live.
        detachAndCloseEngine(gpuEngine)

        return try {
            val cpuEngine = createEngine(modelFile, allowGpu = false)
            engine = cpuEngine
            LiteRtLmProcessRuntime.engineModelPath = modelFile.absolutePath
            runConversation(cpuEngine, prompt)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (responseRejected: IncompleteLocalModelResponseException) {
            throw responseRejected
        } catch (error: OutOfMemoryError) {
            releaseFailedEngine(error)
            throw IllegalStateException(
                "The GPU path failed and Android did not have enough memory for the CPU fallback. " +
                    "Close memory-heavy apps, then retry. The verified model remains installed.",
                error
            )
        } catch (error: LinkageError) {
            releaseFailedEngine(error)
            throw IllegalStateException(
                "A native inference library required for the CPU fallback is unavailable on this device.",
                error
            )
        } catch (error: Exception) {
            releaseFailedEngine(error)
            throw IllegalStateException(
                "The Adreno GPU path failed and the CPU fallback could not complete: ${error.message ?: "local inference failed"}",
                error
            )
        }
    }

    private fun releaseFailedEngine(primaryFailure: Throwable) {
        val failedEngine = engine ?: return
        try {
            detachAndCloseEngine(failedEngine)
        } catch (closeFailure: Throwable) {
            // Preserve the original CPU failure while retaining cleanup evidence.
            if (closeFailure !== primaryFailure) primaryFailure.addSuppressed(closeFailure)
        }
    }

    private fun detachAndCloseEngine(engineToClose: Engine) {
        LiteRtNativeResourceClosePolicy.detachBeforeClose(
            resource = engineToClose,
            detach = {
                engine = null
                LiteRtLmProcessRuntime.engineModelPath = null
                activeBackend = null
            },
            close = { it.close() },
            onFailure = ::markNativeRuntimePoisoned
        )
    }

    private fun detachAndCloseConversation(conversation: Conversation) {
        LiteRtNativeResourceClosePolicy.detachBeforeClose(
            resource = conversation,
            detach = {
                if (pendingConversation === conversation) {
                    pendingConversation = null
                    pendingConversationCompletion = null
                }
            },
            close = { it.close() },
            onFailure = ::markNativeRuntimePoisoned
        )
    }

    private fun markNativeRuntimePoisoned(@Suppress("UNUSED_PARAMETER") failure: Throwable) {
        LiteRtLmProcessRuntime.nativeRuntimePoisoned = true
        currentStatus = LocalModelStatus.FAILED
    }

    private suspend fun runConversation(activeEngine: Engine, prompt: String): String {
        latestDecodedTokenCount = null
        val conversationConfig = ConversationConfig(
            systemInstruction = Contents.of(JarvisCoreCharter.systemInstruction(prompt)),
            initialMessages = emptyList(),
            maxOutputToken = JarvisLocalModelPolicy.MAX_OUTPUT_TOKENS,
            // Keep Qwen3's reasoning channel enabled, but cap the budget so this
            // device can finish a useful answer without an unbounded decode.
            channels = listOf(
                Channel(
                    channelName = JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_NAME,
                    start = JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_START,
                    end = JarvisLocalModelPolicy.QWEN3_THOUGHT_CHANNEL_END
                )
            ),
            thinkingConfig = ThinkingConfig(enableThinking = true, thinkingTokenBudget = THINKING_TOKEN_BUDGET),
            prefillPrefaceOnInit = false
        )
        val conversation = activeEngine.createConversation(conversationConfig)
        val callbackFinished = CompletableDeferred<Unit>()
        val response = StringBuilder()
        var finishReason: String? = null
        var ownershipTransferred = false

        try {
            suspendCancellableCoroutine<Unit> { continuation ->
                if (!continuation.isActive) {
                    callbackFinished.complete(Unit)
                    return@suspendCancellableCoroutine
                }
                try {
                    // Use the callback API directly. The upstream Flow adapter's
                    // awaitClose cleanup is empty in LiteRT-LM 0.21.0, so cancelling
                    // collect() alone does not cancel native inference. Publish the
                    // active state immediately before entering the native stream so
                    // device instrumentation can prove cancellation hit live inference.
                    nativeStreamProducedContent = false
                    nativeStreamActive = true
                    conversation.sendMessageStream(prompt, object : MessageCallback {
                        override fun onMessage(message: Message) {
                            if (!continuation.isActive) return
                            message.finishReason?.let { finishReason = it }
                            if (message.role == Role.MODEL) {
                                // LiteRT-LM exposes named channels (including Qwen3's
                                // private thought channel) separately from visible contents.
                                // Append only contents; never stringify or expose channels.
                                val chunk = message.contents.toString()
                                if (chunk.isNotEmpty()) nativeStreamProducedContent = true
                                response.append(chunk)
                            }
                        }

                        override fun onDone() {
                            nativeStreamActive = false
                            callbackFinished.complete(Unit)
                            if (continuation.isActive) continuation.resume(Unit)
                        }

                        override fun onError(throwable: Throwable) {
                            nativeStreamActive = false
                            callbackFinished.complete(Unit)
                            if (continuation.isActive) continuation.resumeWithException(throwable)
                        }
                    })
                } catch (error: Throwable) {
                    nativeStreamActive = false
                    callbackFinished.complete(Unit)
                    if (continuation.isActive) continuation.resumeWithException(error)
                }
            }

            check(callbackFinished.isCompleted) {
                "LiteRT-LM returned before its native completion callback."
            }
            // v0.21.0 uses "stop" for both natural EOS and maxOutputToken exhaustion.
            // BenchmarkInfo is the supported Kotlin API which reports the decode-token count.
            val decodedTokenCount = conversation.getBenchmarkInfo().lastDecodeTokenCount
            latestDecodedTokenCount = decodedTokenCount
            JarvisLocalModelPolicy.requireCompleteTurn(
                finishReason = finishReason,
                decodedTokenCount = decodedTokenCount,
                maxOutputTokens = JarvisLocalModelPolicy.MAX_OUTPUT_TOKENS
            )
            return response.toString().trim().also { answer ->
                check(answer.isNotBlank()) { "The local model returned an empty response." }
            }
        } catch (cancelled: CancellationException) {
            // Cancellation must reach the native runtime, and the conversation
            // must remain alive until its terminal callback confirms the stream ended.
            val completed = withContext(NonCancellable + inferenceDispatcher) {
                runCatching { conversation.cancelProcess() }
                withTimeoutOrNull(CANCEL_WAIT_TIMEOUT_MS) {
                    callbackFinished.await()
                    true
                } ?: false
            }
            if (!completed) {
                // Keep ownership so neither a new turn nor Engine.close() can race
                // a native stream whose cancellation has not been acknowledged.
                pendingConversation = conversation
                pendingConversationCompletion = callbackFinished
                ownershipTransferred = true
            }
            throw cancelled
        } finally {
            if (!ownershipTransferred) {
                check(callbackFinished.isCompleted) {
                    "Refusing to close a LiteRT-LM conversation before native inference has stopped."
                }
                detachAndCloseConversation(conversation)
            }
        }
    }

    private fun closeCompletedPendingConversation() {
        val pending = pendingConversation ?: return
        val completion = pendingConversationCompletion
        check(completion?.isCompleted == true) {
            "A previous offline inference is still stopping. JARVIS will not start another turn until native cancellation completes."
        }
        detachAndCloseConversation(pending)
    }

    /**
     * Unloads the resident native model to return physical RAM to Android while
     * keeping this provider lifecycle lease alive. The same Activity can load
     * the model again later when the owner switches back to Offline-only.
     */
    suspend fun unloadEngine() {
        if (providerLease.isReleased) return
        lock.withLock {
            // Do not let a late callback from a disposed Activity unload a model
            // now owned by a replacement Activity/provider.
            if (providerLease.isReleased) return@withLock
            closeEngineResourcesLocked()
        }
    }

    /**
     * Releases this provider lifecycle. Only the final provider lease may close
     * the process-wide native runtime; a recreated Activity keeps it alive.
     */
    suspend fun shutdown() {
        val shutdownPermit = providerLease.beginShutdown() ?: return
        try {
            // Provider creation is synchronous, so lease acquisition can race
            // with a coroutine waiting for operationLock. The registry commits
            // the final-close decision while holding its own lock *after* this
            // provider owns operationLock. Acquisitions before commit cancel the
            // close; acquisitions after commit are a new runtime generation and
            // cannot enter native code until cleanup and permit release complete.
            withContext(NonCancellable) {
                lock.withLock {
                    try {
                        if (shutdownPermit.commit()) closeEngineResourcesLocked()
                    } finally {
                        // Clear the registry gate before releasing operationLock:
                        // a next-generation provider may enter immediately afterward.
                        shutdownPermit.finish()
                    }
                }
            }
        } finally {
            // Idempotent fallback for failures while acquiring the operation lock.
            shutdownPermit.finish()
        }
    }

    /** Must be called while holding the process-wide operation lock. */
    private suspend fun closeEngineResourcesLocked() {
        withContext(inferenceDispatcher) {
            val pending = pendingConversation
            if (pending != null) {
                val completion = checkNotNull(pendingConversationCompletion)
                if (!completion.isCompleted) {
                    pending.cancelProcess()
                    val completed = withTimeoutOrNull(CANCEL_WAIT_TIMEOUT_MS) {
                        completion.await()
                        true
                    } ?: false
                    check(completed) {
                        "Native inference cancellation is not yet confirmed. The local engine remains open to avoid unsafe cleanup."
                    }
                }
                detachAndCloseConversation(pending)
            }

            val currentEngine = engine
            if (currentEngine != null) detachAndCloseEngine(currentEngine)
            LiteRtLmProcessRuntime.engineModelPath = null
            activeBackend = null
            currentStatus = if (LiteRtLmProcessRuntime.nativeRuntimePoisoned) {
                LocalModelStatus.FAILED
            } else if (JarvisLocalModelManager.isInstalled(appContext)) {
                LocalModelStatus.READY
            } else {
                LocalModelStatus.NOT_DOWNLOADED
            }
        }
    }

    private suspend fun createEngine(modelFile: File, allowGpu: Boolean = true): Engine {
        val activityManager = appContext.getSystemService(Context.ACTIVITY_SERVICE) as ActivityManager
        val memory = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        val choice = JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = memory.totalMem,
            availableRamBytes = memory.availMem,
            lowMemory = memory.lowMemory,
            allowGpu = allowGpu
        )

        return when (choice) {
            JarvisLocalModelPolicy.BackendChoice.GPU -> {
                try {
                    createEngineWithBackend(
                        modelFile = modelFile,
                        backend = Backend.GPU(),
                        backendName = GPU_BACKEND
                    )
                } catch (gpuInitializationFailure: OutOfMemoryError) {
                    createCpuFallbackAfterGpuInitializationFailure(modelFile, activityManager, gpuInitializationFailure)
                } catch (gpuInitializationFailure: LinkageError) {
                    createCpuFallbackAfterGpuInitializationFailure(modelFile, activityManager, gpuInitializationFailure)
                } catch (gpuInitializationFailure: Exception) {
                    createCpuFallbackAfterGpuInitializationFailure(modelFile, activityManager, gpuInitializationFailure)
                }
            }
            JarvisLocalModelPolicy.BackendChoice.CPU ->
                createEngineWithBackend(
                    modelFile = modelFile,
                    backend = Backend.CPU(threadCount = CPU_THREADS),
                    backendName = CPU_BACKEND
                )
            JarvisLocalModelPolicy.BackendChoice.REJECT ->
                error(
                    "JARVIS needs sufficient Android-reported memory to load the high-quality Qwen3 1.7B model. " +
                        "The GPU path requires at least 2 GiB Android-reported available RAM; CPU fallback requires 4 GiB. " +
                        "Close memory-heavy apps and retry. Memory extension is not counted toward the device's total system RAM."
                )
        }
    }

    private suspend fun createCpuFallbackAfterGpuInitializationFailure(
        modelFile: File,
        activityManager: ActivityManager,
        gpuFailure: Throwable
    ): Engine {
        val refreshedMemory = ActivityManager.MemoryInfo().also(activityManager::getMemoryInfo)
        return when (JarvisLocalModelPolicy.chooseBackend(
            totalRamBytes = refreshedMemory.totalMem,
            availableRamBytes = refreshedMemory.availMem,
            lowMemory = refreshedMemory.lowMemory,
            allowGpu = false
        )) {
            JarvisLocalModelPolicy.BackendChoice.CPU ->
                createEngineWithBackend(
                    modelFile = modelFile,
                    backend = Backend.CPU(threadCount = CPU_THREADS),
                    backendName = CPU_BACKEND
                )
            else -> throw IllegalStateException(
                "The Adreno GPU backend could not initialize, and Android reports insufficient available RAM for the CPU fallback. " +
                    "Close memory-heavy apps and retry.",
                gpuFailure
            )
        }
    }

    private suspend fun createEngineWithBackend(
        modelFile: File,
        backend: Backend,
        backendName: String
    ): Engine {
        val cacheDirectory = File(appContext.cacheDir, "litertlm-cache")
        check(cacheDirectory.mkdirs() || cacheDirectory.isDirectory) {
            "Could not create the LiteRT-LM cache directory."
        }
        val created = Engine(
            EngineConfig(
                modelPath = modelFile.absolutePath,
                backend = backend,
                maxNumTokens = MAX_CONTEXT_TOKENS,
                cacheDir = cacheDirectory.absolutePath
            )
        )
        // LiteRT-LM's v0.21.0 BenchmarkInfo exposes the decoded-token count
        // needed to distinguish natural "stop" from output-budget exhaustion.
        // enableBenchmark is process-global and is read synchronously by initialize().
        // JARVIS owns all of its LiteRT-LM Engine construction on the same serial
        // inference dispatcher, so scope the flag to this initialization only.
        val previousBenchmarkSetting = ExperimentalFlags.enableBenchmark
        try {
            ExperimentalFlags.enableBenchmark = true
            // Engine.close() is invalid when initialize() throws. Publish the
            // engine only after initialization succeeds and never close a failed init.
            created.initialize()
        } finally {
            ExperimentalFlags.enableBenchmark = previousBenchmarkSetting
        }
        activeBackend = backendName
        return created
    }

    private companion object {
        private const val CPU_THREADS = 4
        private const val MAX_CONTEXT_TOKENS = 2_048
        private const val THINKING_TOKEN_BUDGET = 128
        private const val CANCEL_WAIT_TIMEOUT_MS = 15_000L
        private const val MAX_PROMPT_CHARS = 6_000
        private const val GPU_BACKEND = "GPU (Adreno/OpenCL)"
        private const val CPU_BACKEND = "CPU (LiteRT CPU)"

    }
}
