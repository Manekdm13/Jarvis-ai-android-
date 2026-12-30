package com.manekdm13.jarvis

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.Message
import com.google.ai.edge.litertlm.Role
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlinx.coroutines.flow.collect

import java.io.File

/**
 * Single-engine, single-conversation local provider. Initialization and inference always run
 * off the main thread; the mutex prevents concurrent native inference on one engine.
 */
internal class LiteRtLocalAiProvider(
    context: Context,
    private val modelManager: LocalModelManager
) : LocalAiProvider {
    private val appContext = context.applicationContext
    private val inferenceMutex = Mutex()
    @Volatile private var currentStatus = LocalModelStatus.NOT_DOWNLOADED
    private var engine: Engine? = null
    private var conversation: com.google.ai.edge.litertlm.Conversation? = null

    override val status: LocalModelStatus
        get() = when {
            currentStatus == LocalModelStatus.LOADING || currentStatus == LocalModelStatus.BUSY -> currentStatus
            modelManager.isDownloaded() -> LocalModelStatus.READY
            currentStatus == LocalModelStatus.FAILED -> LocalModelStatus.FAILED
            else -> LocalModelStatus.NOT_DOWNLOADED
        }

    override suspend fun generate(prompt: String): String = withContext(Dispatchers.IO) {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        require(prompt.length <= MAX_PROMPT_CHARS) { "Offline prompt is too long for the local model." }
        inferenceMutex.withLock {
            val activeConversation = ensureInitialized()
            currentStatus = LocalModelStatus.BUSY
            try {
                val answer = StringBuilder()
                activeConversation.sendMessageStream(prompt).collect { message ->
                    if (isUserVisibleAnswer(message)) {
                        answer.append(message.toString())
                        check(answer.length <= MAX_OUTPUT_CHARS) {
                            "The local model response exceeded JARVIS's output safety limit."
                        }
                    }
                }
                answer.toString().trim().also {
                    check(it.isNotEmpty()) { "The local model returned an empty answer." }
                }
            } catch (cancelled: CancellationException) {
                throw cancelled
            } finally {
                currentStatus = if (modelManager.isDownloaded()) LocalModelStatus.READY else LocalModelStatus.FAILED
            }
        }
    }

    private suspend fun ensureInitialized(): com.google.ai.edge.litertlm.Conversation {
        conversation?.let { return it }
        currentStatus = LocalModelStatus.LOADING
        check(modelManager.verifyInstalledModel()) {
            currentStatus = LocalModelStatus.NOT_DOWNLOADED
            "The offline model is missing or failed its SHA-256 integrity check. Download it again in Settings."
        }
        val cacheDirectory = File(appContext.cacheDir, "litert-model-cache")
        check(cacheDirectory.exists() || cacheDirectory.mkdirs()) {
            currentStatus = LocalModelStatus.FAILED
            "JARVIS could not create the local model cache."
        }
        val createdEngine = Engine(
            EngineConfig(
                modelPath = modelManager.modelFile.absolutePath,
                backend = Backend.CPU(),
                cacheDir = cacheDirectory.absolutePath
            )
        )
        try {
            createdEngine.initialize()
            val createdConversation = createdEngine.createConversation()
            engine = createdEngine
            conversation = createdConversation
            currentStatus = LocalModelStatus.READY
            return createdConversation
        } catch (error: Throwable) {
            runCatching { createdEngine.close() }
            currentStatus = LocalModelStatus.FAILED
            throw error
        }
    }

    private fun isUserVisibleAnswer(message: Message): Boolean {
        if (message.role != Role.MODEL) return false
        val channels = message.channels.keys
        if (channels.any { it.equals("thought", true) || it.equals("analysis", true) }) return false
        return channels.isEmpty() || channels.any { it.equals("final", true) || it.equals("answer", true) }
    }

    suspend fun shutdown() = withContext(Dispatchers.IO) {
        inferenceMutex.withLock {
            runCatching { conversation?.close() }
            conversation = null
            runCatching { engine?.close() }
            engine = null
            currentStatus = if (modelManager.isDownloaded()) LocalModelStatus.READY else LocalModelStatus.NOT_DOWNLOADED
        }
    }

    companion object {
        private const val MAX_PROMPT_CHARS = 12_000
        private const val MAX_OUTPUT_CHARS = 16_000
    }
}
