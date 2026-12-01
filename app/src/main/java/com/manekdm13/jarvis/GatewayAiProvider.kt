package com.manekdm13.jarvis

/**
 * Adapter for the existing Cloudflare gateway. Keeps gateway credentials and conversation
 * context outside the routing policy; the router receives only the prompt and provider result.
 */
internal class GatewayOnlineAiProvider(
    private val gatewayUrl: String,
    private val history: String,
    private val sectionId: String?
) : OnlineAiProvider {
    override suspend fun generate(prompt: String): String =
        AiGatewayClient.reply(gatewayUrl, prompt, history, sectionId)
}

/** Placeholder until a real on-device inference runtime/model is installed and validated. */
internal class UnavailableLocalAiProvider : LocalAiProvider {
    override val status: LocalModelStatus = LocalModelStatus.NOT_DOWNLOADED

    override suspend fun generate(prompt: String): String {
        error("Offline AI is not installed yet. Connect to the internet or download a local model when available.")
    }
}
