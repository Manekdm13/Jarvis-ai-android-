package com.manekdm13.jarvis

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import java.io.Closeable
import java.io.File
import java.security.MessageDigest
import java.util.concurrent.Executors
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.withContext

/**
 * CPU-first on-device inference for the existing JARVIS assistant.
 *
 * The model is deliberately stored outside the APK in app-private files. This
 * class never downloads weights: an explicit, separately verified model
 * installation must place the file and provide its pinned SHA-256 first.
 */
internal class LiteRtLmLocalAiProvider(
    context: Context,
    private val expectedSha256: String
) : LocalAiProvider, Closeable {
    private val modelFile = File(File(context.applicationContext.filesDir, MODEL_DIRECTORY), MODEL_FILE_NAME)
    private val dispatcher = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "jarvis-litert-inference").apply { isDaemon = true }
    }.asCoroutineDispatcher()

    @Volatile
    private var currentStatus = LocalModelStatus.NOT_DOWNLOADED

    private var engine: Engine? = null
    private var conversation: com.google.ai.edge.litertlm.Conversation? = null

    override val status: LocalModelStatus
        get() = currentStatus

    /** Load and verify a previously installed model without blocking the UI thread. */
    suspend fun prepare() = withContext(dispatcher) {
        if (currentStatus == LocalModelStatus.READY) return@withContext
        if (!modelFile.isFile || modelFile.length() <= 0L) {
            currentStatus = LocalModelStatus.NOT_DOWNLOADED
            return@withContext
        }
        require(expectedSha256.matches(SHA256_PATTERN)) {
            "A pinned SHA-256 is required before the local model can be loaded."
        }
        currentStatus = LocalModelStatus.LOADING
        try {
            val actualDigest = modelFile.sha256()
            check(actualDigest.equals(expectedSha256, ignoreCase = true)) {
                "Local model integrity check failed; the model was not loaded."
            }
            val candidate = Engine(
                EngineConfig(
                    modelPath = modelFile.absolutePath,
                    backend = Backend.CPU()
                )
            )
            engine = candidate
            candidate.initialize()
            val candidateConversation = candidate.createConversation()
            conversation = candidateConversation
            currentStatus = LocalModelStatus.READY
        } catch (error: Exception) {
            runCatching { conversation?.close() }
            runCatching { engine?.close() }
            conversation = null
            engine = null
            currentStatus = LocalModelStatus.FAILED
            throw error
        }
    }

    override suspend fun generate(prompt: String): String = withContext(dispatcher) {
        check(currentStatus == LocalModelStatus.READY) {
            "The on-device JARVIS model is not ready (status: $currentStatus)."
        }
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        val activeConversation = checkNotNull(conversation) {
            "The local conversation was not initialized."
        }
        currentStatus = LocalModelStatus.BUSY
        try {
            val output = StringBuilder()
            activeConversation.sendMessageStream(prompt).collect { chunk ->
                output.append(chunk)
            }
            output.toString().trim().also {
                check(it.isNotEmpty()) { "The local model returned an empty response." }
            }
        } catch (error: Exception) {
            currentStatus = LocalModelStatus.FAILED
            throw error
        } finally {
            if (currentStatus == LocalModelStatus.BUSY) currentStatus = LocalModelStatus.READY
        }
    }

    override fun close() {
        // All native resource operations are serialized with inference.
        kotlinx.coroutines.runBlocking(dispatcher) {
            runCatching { conversation?.close() }
            conversation = null
            runCatching { engine?.close() }
            engine = null
            currentStatus = LocalModelStatus.NOT_DOWNLOADED
        }
        dispatcher.close()
    }

    private fun File.sha256(): String {
        val digest = MessageDigest.getInstance("SHA-256")
        inputStream().buffered().use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { byte -> "%02x".format(byte.toInt() and 0xff) }
    }

    private companion object {
        const val MODEL_DIRECTORY = "models"
        const val MODEL_FILE_NAME = "jarvis-model.litertlm"
        val SHA256_PATTERN = Regex("^[a-fA-F0-9]{64}$")
    }
}
