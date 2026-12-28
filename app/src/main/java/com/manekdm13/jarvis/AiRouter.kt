package com.manekdm13.jarvis

import kotlinx.coroutines.CancellationException

internal enum class AiMode { AUTO, ONLINE_ONLY, OFFLINE_ONLY }
internal enum class LocalModelStatus { NOT_DOWNLOADED, DOWNLOADING, VERIFICATION_REQUIRED, READY, LOADING, BUSY, FAILED }

internal fun LocalModelStatus.canAttemptLocalInference(): Boolean =
    this == LocalModelStatus.READY || this == LocalModelStatus.VERIFICATION_REQUIRED
internal enum class AiResponseSource { ONLINE, LOCAL }

internal data class RoutedAiResponse(val text: String, val source: AiResponseSource) {
    init { require(text.isNotBlank()) { "AI response must not be blank." } }
}

internal interface OnlineAiProvider { suspend fun generate(prompt: String): String }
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
            AiMode.ONLINE_ONLY -> RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)
            AiMode.OFFLINE_ONLY -> generateLocal(prompt)
            AiMode.AUTO -> {
                try {
                    // Preserve answer quality when connected. Offline-only remains fully local.
                    RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)
                } catch (cancelled: CancellationException) {
                    throw cancelled
                } catch (onlineFailure: Exception) {
                    if (!local.status.canAttemptLocalInference()) throw onlineFailure
                    generateLocal(prompt)
                }
            }
        }
    }

    private suspend fun generateLocal(prompt: String): RoutedAiResponse {
        check(local.status.canAttemptLocalInference()) {
            "Offline AI model is not ready (status: ${local.status}). Download or verify the model first."
        }
        return RoutedAiResponse(local.generate(prompt).requireResponse(), AiResponseSource.LOCAL)
    }

    private fun String.requireResponse(): String {
        val normalized = trim()
        check(normalized.isNotEmpty()) { "AI provider returned an empty response." }
        return normalized
    }
}
