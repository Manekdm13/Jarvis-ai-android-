package com.manekdm13.jarvis

internal class GatewayOnlineAiProvider(
    private val gatewayUrl: String,
    private val history: String,
    private val sectionId: String?
) : OnlineAiProvider {
    override suspend fun generate(prompt: String): String =
        AiGatewayClient.reply(gatewayUrl, prompt, history, sectionId)

    override suspend fun generateStructured(prompt: String): AiProviderResult {
        val response = AiGatewayClient.chat(gatewayUrl, prompt, history, sectionId)
        return AiProviderResult(
            text = response.reply,
            capabilityAssessmentJson = response.capabilityAssessment?.toString()
        )
    }
}

internal class UnavailableLocalAiProvider : LocalAiProvider {
    override val status: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED
    override suspend fun generate(prompt: String): String {
        error("Offline AI model is not installed yet. Install a verified local model to enable on-device JARVIS inference.")
    }
}
