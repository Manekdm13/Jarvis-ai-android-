package com.manekdm13.jarvis

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import java.io.File
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.withContext

/**
 * Process-scoped LiteRT-LM adapter. Engine and Conversation are owned by one
 * background thread because LiteRT-LM initialization, generation, and close
 * are blocking/native operations and must not run on the UI thread.
 */
internal class LiteRtLocalAiProvider(context: Context) : LocalAiProvider, AutoCloseable {
    private val appContext = context.applicationContext
    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "jarvis-local-ai").apply { isDaemon = true }
    }
    private val dispatcher = executor.asCoroutineDispatcher()
    private val closed = AtomicBoolean(false)

    @Volatile
    private var currentStatus: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED

    override val status: LocalModelStatus
        get() = currentStatus

    private var engine: Engine? = null
    private var conversation: Conversation? = null

    /**
     * Loads only a model already present in app-private storage. This method
     * never downloads or contacts a remote service.
     */
    suspend fun loadIfPresent(modelFile: File = File(appContext.filesDir, MODEL_FILE_NAME)) {
        withContext(dispatcher) {
            check(!closed.get()) { "Local AI provider is closed." }
            if (currentStatus == LocalModelStatus.READY || currentStatus == LocalModelStatus.BUSY) return@withContext
            val modelStore = LiteRtModelStore(appContext)
            if (modelFile != modelStore.modelFile || !modelStore.isReady()) {
                currentStatus = LocalModelStatus.NOT_DOWNLOADED
                return@withContext
            }

            currentStatus = LocalModelStatus.LOADING
            var initializedEngine: Engine? = null
            try {
                val candidate = Engine(
                    EngineConfig(
                        modelPath = modelFile.absolutePath,
                        backend = Backend.CPU(),
                        cacheDir = appContext.cacheDir.absolutePath
                    )
                )
                candidate.initialize()
                initializedEngine = candidate
                val candidateConversation = candidate.createConversation(
                    ConversationConfig(
                        systemInstruction = Contents.of(
                            "You are JARVIS, the user's private on-device assistant. " +
                                "Be accurate, concise, honest about uncertainty, and never claim " +
                                "to have executed an action unless a trusted tool confirms it. " +
                                "Do not bypass approvals or security boundaries."
                        )
                    )
                )
                engine = candidate
                conversation = candidateConversation
                currentStatus = LocalModelStatus.READY
            } catch (error: Exception) {
                runCatching { conversation?.close() }
                conversation = null
                // LiteRT-LM requires that an Engine whose initialize() failed is not closed.
                if (initializedEngine != null) runCatching { initializedEngine.close() }
                engine = null
                currentStatus = LocalModelStatus.FAILED
                throw error
            }
        }
    }

    override suspend fun generate(prompt: String): String = withContext(dispatcher) {
        check(!closed.get()) { "Local AI provider is closed." }
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        check(currentStatus == LocalModelStatus.READY) {
            "Offline AI model is not ready (status: $currentStatus)."
        }
        currentStatus = LocalModelStatus.BUSY
        try {
            val output = StringBuilder()
            checkNotNull(conversation).sendMessageAsync(prompt).collect { chunk ->
                output.append(chunk.toString())
            }
            output.toString().trim().also {
                check(it.isNotBlank()) { "Local AI model returned an empty response." }
            }
        } finally {
            currentStatus = if (conversation != null) LocalModelStatus.READY else LocalModelStatus.FAILED
        }
    }

    override fun close() {
        if (!closed.compareAndSet(false, true)) return
        runCatching {
            executor.execute {
                runCatching { conversation?.close() }
                conversation = null
                runCatching { engine?.close() }
                engine = null
                currentStatus = LocalModelStatus.NOT_DOWNLOADED
            }
        }
        // Closing the dispatcher shuts down the executor after queued cleanup runs.
        dispatcher.close()
    }

    companion object {
        const val MODEL_FILE_NAME = "jarvis-model.litertlm"
    }
}
