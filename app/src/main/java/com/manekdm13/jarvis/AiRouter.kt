package com.manekdm13.jarvis

import kotlinx.coroutines.CancellationException

/**
 * Routing policy for the local/online AI boundary.
 *
 * This contract intentionally contains no model runtime or network implementation. A runtime
 * adapter can be added later without coupling model files, JNI, or provider secrets to UI code.
 */
internal enum class AiMode {
    /** Use online AI first; fall back to local inference only when it is ready. */
    AUTO,
    /** Never call local inference. */
    ONLINE_ONLY,
    /** Never send the prompt to the network. */
    OFFLINE_ONLY
}

internal enum class LocalModelStatus {
    NOT_DOWNLOADED,
    DOWNLOADING,
    READY,
    LOADING,
    BUSY,
    FAILED
}

internal enum class AiResponseSource {
    ONLINE,
    LOCAL
}

internal data class RoutedAiResponse(
    val text: String,
    val source: AiResponseSource
) {
    init {
        require(text.isNotBlank()) { "AI response must not be blank." }
    }
}

internal interface OnlineAiProvider {
    suspend fun generate(prompt: String): String
}

internal interface LocalAiProvider {
    val status: LocalModelStatus
    suspend fun generate(prompt: String): String
}

internal class AiRouter(
    private val online: OnlineAiProvider,
    private val local: LocalAiProvider
) {
    suspend fun generate(prompt: String, mode: AiMode): RoutedAiResponse {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }

        return when (mode) {
            AiMode.ONLINE_ONLY -> RoutedAiResponse(
                text = online.generate(prompt).requireResponse(),
                source = AiResponseSource.ONLINE
            )

            AiMode.OFFLINE_ONLY -> generateLocal(prompt)

            AiMode.AUTO -> {
                try {
                    RoutedAiResponse(
                        text = online.generate(prompt).requireResponse(),
                        source = AiResponseSource.ONLINE
                    )
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (onlineFailure: Exception) {
                    if (local.status != LocalModelStatus.READY) throw onlineFailure
                    generateLocal(prompt)
                }
            }
        }
    }

    private suspend fun generateLocal(prompt: String): RoutedAiResponse {
        check(local.status == LocalModelStatus.READY) {
            "Offline AI model is not ready (status: ${local.status}). Download or load a model first."
        }
        return RoutedAiResponse(
            text = local.generate(prompt).requireResponse(),
            source = AiResponseSource.LOCAL
        )
    }

    private fun String.requireResponse(): String {
        val normalized = trim()
        check(normalized.isNotEmpty()) { "AI provider returned an empty response." }
        return normalized
    }
}
