package com.manekdm13.jarvis

import android.content.Context
import com.google.ai.edge.litertlm.Backend
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Conversation
import com.google.ai.edge.litertlm.ConversationConfig
import com.google.ai.edge.litertlm.Engine
import com.google.ai.edge.litertlm.EngineConfig
import com.google.ai.edge.litertlm.ThinkingConfig
import java.util.concurrent.Executors
import kotlin.coroutines.cancellation.CancellationException
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.asCoroutineDispatcher
import kotlinx.coroutines.flow.collect
import kotlinx.coroutines.withContext

internal class LiteRtLocalAiProvider(
    context: Context,
    private val systemInstruction: String
) : LocalAiProvider {
    private val appContext = context.applicationContext

    override val status: LocalModelStatus
        get() = if (JarvisLocalModelManager.isInstalled(appContext)) {
            LocalModelStatus.READY
        } else {
            LocalModelStatus.NOT_DOWNLOADED
        }

    override suspend fun generate(prompt: String): String {
        check(status == LocalModelStatus.READY) {
            "Offline AI model is not installed. Open Settings and download the ${JarvisLocalModelManager.MODEL_LABEL} model first."
        }
        return LiteRtLocalRuntime.generate(appContext, prompt, systemInstruction)
    }

    companion object {
        /** Release the native model on Android memory pressure. */
        suspend fun unload() = LiteRtLocalRuntime.unload()
    }
}

private object LiteRtLocalRuntime {
    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "jarvis-litert-engine").apply { isDaemon = true }
    }
    private val dispatcher = executor.asCoroutineDispatcher()
    private var engine: Engine? = null
    private var loadedModelPath: String? = null

    suspend fun unload() = withContext(dispatcher) {
        val current = engine
        try {
            current?.close()
        } finally {
            engine = null
            loadedModelPath = null
        }
    }

    suspend fun generate(context: Context, prompt: String, systemInstruction: String): String =
        withContext(dispatcher) {
            require(prompt.length <= 6_000) {
                "This offline model supports prompts up to 6,000 characters. Shorten the request or use Online mode for longer input."
            }
            val model = JarvisLocalModelManager.modelFile(context)
            check(JarvisLocalModelManager.verifyInstalled(context)) {
                "The offline model is missing or failed its integrity check. Download it again in Settings."
            }

            if (engine == null || loadedModelPath != model.absolutePath) {
                engine?.close()
                engine = null
                loadedModelPath = null
                val candidate = Engine(
                    EngineConfig(
                        modelPath = model.absolutePath,
                        backend = Backend.CPU(),
                        cacheDir = context.cacheDir.absolutePath
                    )
                )
                // Keep the candidate only after initialize succeeds. LiteRT-LM requires
                // that an engine whose initialization failed is not closed.
                candidate.initialize()
                engine = candidate
                loadedModelPath = model.absolutePath
            }

            val conversation: Conversation = checkNotNull(engine).createConversation(
                ConversationConfig(
                    systemInstruction = Contents.of(
                        systemInstruction.take(3_000).ifBlank {
                            "You are JARVIS, a concise and helpful offline assistant. Be clear about uncertainty."
                        }
                    ),
                    // Keep private reasoning off the user-visible stream and cap output for the 4K model.
                    thinkingConfig = ThinkingConfig(enableThinking = false, thinkingTokenBudget = 0),
                    maxOutputToken = 512
                )
            )
            try {
                val answer = StringBuilder()
                conversation.sendMessageAsync(prompt).collect { chunk ->
                    answer.append(chunk.toString())
                }
                answer.toString().trim().also {
                    check(it.isNotBlank()) { "The offline model returned an empty response." }
                }
            } catch (cancelled: CancellationException) {
                withContext(NonCancellable) {
                    runCatching { conversation.cancelProcess() }
                }
                throw cancelled
            } finally {
                // Conversations own native resources. Close after success, failure, and cancellation.
                withContext(NonCancellable) {
                    runCatching { conversation.close() }
                }
            }
        }
}
