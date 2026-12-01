package com.manekdm13.jarvis

internal class GatewayOnlineAiProvider(
    private val gatewayUrl: String,
    private val history: String,
    private val sectionId: String?
) : OnlineAiProvider {
    override suspend fun generate(prompt: String): String =
        AiGatewayClient.reply(gatewayUrl, prompt, history, sectionId)
}

internal class UnavailableLocalAiProvider : LocalAiProvider {
    override val status: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED
    override suspend fun generate(prompt: String): String {
        error("Offline AI is not installed yet. Connect to the internet or download a local model when available.")
    }
}
