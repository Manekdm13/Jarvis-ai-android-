package com.manekdm13.jarvis

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * Adapts the existing structured Cloudflare chat endpoint to JARVIS's
 * provider-independent router while retaining capability/mission metadata.
 */
internal class GatewayOnlineAiProvider(
    private val gatewayUrl: String,
    private val message: String,
    private val history: String,
    private val specialistId: String?
) : OnlineAiProvider {
    @Volatile
    var lastResponse: GatewayChatResponse? = null
        private set

    override suspend fun generate(prompt: String): String = withContext(Dispatchers.IO) {
        require(gatewayUrl.isNotBlank()) { "Online AI gateway is not configured." }
        AiGatewayClient.chat(gatewayUrl, message, history, specialistId).also {
            lastResponse = it
        }.reply
    }
}
