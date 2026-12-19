package com.manekdm13.jarvis

import kotlinx.coroutines.CancellationException

internal enum class AiMode { AUTO, ONLINE_ONLY, OFFLINE_ONLY }
internal enum class LocalModelStatus { NOT_DOWNLOADED, DOWNLOADING, READY, LOADING, BUSY, FAILED }
internal enum class AiResponseSource { ONLINE, LOCAL }

internal data class AiProviderResult(
    val text: String,
    val capabilityAssessmentJson: String? = null
)

internal data class RoutedAiResponse(
    val text: String,
    val source: AiResponseSource,
    val capabilityAssessmentJson: String? = null
) {
    init { require(text.isNotBlank()) { "AI response must not be blank." } }
}

internal interface OnlineAiProvider {
    suspend fun generate(prompt: String): String
    suspend fun generateStructured(prompt: String): AiProviderResult =
        AiProviderResult(generate(prompt))
}
internal interface LocalAiProvider {
    val status: LocalModelStatus
    suspend fun generate(prompt: String): String
}

/** One policy boundary for ordinary chat and JARVIS specialist reasoning. */
internal class AiRouter(
    private val online: OnlineAiProvider,
    private val local: LocalAiProvider
) {
    suspend fun generate(prompt: String, mode: AiMode, localContext: String = ""): RoutedAiResponse {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        return when (mode) {
            AiMode.ONLINE_ONLY -> onlineResult(prompt)
            AiMode.OFFLINE_ONLY -> generateLocal(prompt, localContext)
            AiMode.AUTO -> generateLocalFirst(prompt, localContext)
        }
    }

    private suspend fun onlineResult(prompt: String): RoutedAiResponse {
        val result = online.generateStructured(prompt)
        return RoutedAiResponse(result.text.requireResponse(), AiResponseSource.ONLINE, result.capabilityAssessmentJson)
    }

    private suspend fun generateLocalFirst(prompt: String, localContext: String): RoutedAiResponse {
        if (local.status != LocalModelStatus.READY) return onlineResult(prompt)
        try {
            return RoutedAiResponse(local.generate(withLocalContext(prompt, localContext)).requireResponse(), AiResponseSource.LOCAL)
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            // A damaged/unusable local runtime must not strand an online-capable user.
            return onlineResult(prompt)
        }
    }

    private suspend fun generateLocal(prompt: String, localContext: String): RoutedAiResponse {
        check(local.status == LocalModelStatus.READY) {
            "Offline AI model is not ready (status: ${local.status}). Download or load a model first."
        }
        return RoutedAiResponse(local.generate(withLocalContext(prompt, localContext)).requireResponse(), AiResponseSource.LOCAL)
    }

    private fun withLocalContext(prompt: String, context: String): String =
        if (context.isBlank()) prompt else "JARVIS CONTEXT:\\n$context\\n\\nUSER REQUEST:\\n$prompt"

    private fun String.requireResponse(): String {
        val normalized = trim()
        check(normalized.isNotEmpty()) { "AI provider returned an empty response." }
        return normalized
    }
}
