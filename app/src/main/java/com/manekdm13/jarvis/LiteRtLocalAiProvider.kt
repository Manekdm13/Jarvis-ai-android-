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
        suspend fun unload() = LiteRtLocalRuntime.unload()
    }
}

private object LiteRtLocalRuntime {
    private const val MAX_CONTEXT_TOKENS = 4_096
    private val executor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "jarvis-litert-engine").apply { isDaemon = true }
    }
    private val dispatcher = executor.asCoroutineDispatcher()
    private var engine: Engine? = null
    private var loadedModelPath: String? = null

    suspend fun unload() = withContext(dispatcher) {
        closeEngine()
    }

    private fun closeEngine() {
        val current = engine
        // Clear references before closing so a close failure cannot leave a stale engine reusable.
        engine = null
        loadedModelPath = null
        current?.close()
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
                closeEngine()
                val candidate = Engine(
                    EngineConfig(
                        modelPath = model.absolutePath,
                        backend = Backend.CPU(),
                        // Bound the KV cache instead of inheriting a potentially larger model default.
                        // 4,096 tokens still covers the app's 6,000-character prompt limit plus system context.
                        maxNumTokens = MAX_CONTEXT_TOKENS,
                        cacheDir = context.cacheDir.absolutePath
                    )
                )
                try {
                    candidate.initialize()
                } catch (failure: Throwable) {
                    // A failed or cancelled initialization must not leak native engine resources.
                    runCatching { candidate.close() }
                    throw failure
                }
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
                withContext(NonCancellable) {
                    runCatching { conversation.close() }
                }
            }
        }
}
