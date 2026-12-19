package com.manekdm13.jarvis

import kotlinx.coroutines.CancellationException

internal enum class AiMode { AUTO, ONLINE_ONLY, OFFLINE_ONLY }
internal enum class LocalModelStatus { NOT_DOWNLOADED, DOWNLOADING, READY, LOADING, BUSY, FAILED }
internal enum class AiResponseSource { ONLINE, LOCAL }

internal data class RoutedAiResponse(val text: String, val source: AiResponseSource) {
    init { require(text.isNotBlank()) { "AI response must not be blank." } }
}

internal interface OnlineAiProvider { suspend fun generate(prompt: String): String }
internal interface LocalAiProvider {
    val status: LocalModelStatus
    suspend fun generate(prompt: String): String
}

/**
 * JARVIS-owned provider policy. AUTO prefers a ready local model and only
 * falls back to the online adapter when local inference is unavailable or fails.
 * OFFLINE_ONLY is a hard network boundary.
 */
internal class AiRouter(
    private val online: OnlineAiProvider,
    private val local: LocalAiProvider
) {
    suspend fun generate(prompt: String, mode: AiMode): RoutedAiResponse {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        return when (mode) {
            AiMode.ONLINE_ONLY -> onlineResponse(prompt)
            AiMode.OFFLINE_ONLY -> localResponse(prompt)
            AiMode.AUTO -> {
                if (local.status != LocalModelStatus.READY) {
                    onlineResponse(prompt)
                } else {
                    try {
                        localResponse(prompt)
                    } catch (cancelled: CancellationException) {
                        throw cancelled
                    } catch (_: Exception) {
                        onlineResponse(prompt)
                    }
                }
            }
        }
    }

    private suspend fun onlineResponse(prompt: String) =
        RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)

    private suspend fun localResponse(prompt: String): RoutedAiResponse {
        check(local.status == LocalModelStatus.READY) {
            "Offline AI model is not ready (status: ${local.status}). Download or load a model first."
        }
        return RoutedAiResponse(local.generate(prompt).requireResponse(), AiResponseSource.LOCAL)
    }

    private fun String.requireResponse(): String {
        val normalized = trim()
        check(normalized.isNotEmpty()) { "AI provider returned an empty response." }
        return normalized
    }
}
