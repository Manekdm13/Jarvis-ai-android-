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
 * Provider-independent JARVIS routing.
 *
 * AUTO uses the device model whenever it is ready. The owned gateway is a
 * fallback, not the default brain. OFFLINE_ONLY is a hard network boundary.
 */
internal class AiRouter(
    private val online: OnlineAiProvider,
    private val local: LocalAiProvider
) {
    suspend fun generate(prompt: String, mode: AiMode): RoutedAiResponse {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        return when (mode) {
            AiMode.ONLINE_ONLY ->
                RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)
            AiMode.OFFLINE_ONLY -> generateLocal(prompt)
            AiMode.AUTO -> generateLocalFirst(prompt)
        }
    }

    private suspend fun generateLocalFirst(prompt: String): RoutedAiResponse {
        if (local.status != LocalModelStatus.READY) {
            return RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)
        }
        try {
            return RoutedAiResponse(local.generate(prompt).requireResponse(), AiResponseSource.LOCAL)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            // A corrupt/unusable local runtime must not strand an online-capable user.
            return RoutedAiResponse(online.generate(prompt).requireResponse(), AiResponseSource.ONLINE)
        }
    }

    private suspend fun generateLocal(prompt: String): RoutedAiResponse {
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
