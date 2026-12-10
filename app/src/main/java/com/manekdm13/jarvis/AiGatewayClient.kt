package com.manekdm13.jarvis

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

/** HTTP failure returned by the AI gateway, with an explicit retry policy. */
internal class AiGatewayHttpException(
    val statusCode: Int,
    message: String
) : IllegalStateException(message) {
    val isRetryable: Boolean
        get() = statusCode == 408 || statusCode == 425 || statusCode == 429 || statusCode in 500..599
}

internal object AiGatewayClient {
    /** Checks the public, IP-rate-limited gateway without a user-managed secret. */
    fun checkHealth(baseUrl: String): String {
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        val endpoint = when {
            cleanBase.endsWith("/v1/health") -> cleanBase
            cleanBase.endsWith("/v1/chat") -> cleanBase.removeSuffix("/v1/chat") + "/v1/health"
            else -> "$cleanBase/v1/health"
        }
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15_000
            readTimeout = 15_000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = runCatching { JSONObject(body) }.getOrNull()
            if (status == 401) return "Gateway rejected this request. Check that the Worker has the tokenless app routes deployed."
            if (status !in 200..299) {
                val detail = json?.optString("error")?.takeIf { it.isNotBlank() }
                return detail ?: "Gateway health check returned HTTP $status."
            }
            if (json == null || !json.optBoolean("ok", false) || !json.optBoolean("publicAccess", false)) {
                return "Gateway responded, but did not confirm tokenless public access."
            }
            val providers = json.optJSONObject("providers")
            val configured = listOf("gemini", "groq", "openrouter", "workers_ai", "grok")
                .filter { providers?.optBoolean(it, false) == true }
            val providerStatus = if (configured.isEmpty()) "No AI providers are configured." else "Configured AI providers: " + configured.joinToString(", ") + "."
            val browserStatus = when {
                providers?.optBoolean("cloudflare_browser", false) == true -> "Cloudflare Browser is configured."
                providers?.optBoolean("tinyfish", false) == true -> "TinyFish is configured."
                else -> "No browser provider is configured."
            }
            return "Gateway reached successfully. No private token is required. $providerStatus $browserStatus"
        } finally {
            connection.disconnect()
        }
    }

    fun reply(baseUrl: String, message: String, history: String, specialistId: String? = null): String {
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        val endpoint = if (cleanBase.endsWith("/v1/chat")) cleanBase else "$cleanBase/v1/chat"
        val payload = JSONObject()
            .put("message", message)
            .put("history", history.takeLast(12_000))
            .put("specialistId", specialistId?.takeIf { it.isNotBlank() } ?: JSONObject.NULL)

        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 30_000
            readTimeout = 60_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
        }
        try {
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val response = runCatching { JSONObject(responseText) }.getOrNull()
            if (status !in 200..299) {
                val messageText = response?.optString("error")?.takeIf { it.isNotBlank() }
                    ?: "AI gateway returned HTTP $status."
                val providerDetails = response?.optJSONArray("details")?.let { details ->
                    (0 until details.length()).mapNotNull { index ->
                        details.optString(index).takeIf { it.isNotBlank() }
                    }.distinct().joinToString("; ")
                }?.takeIf { it.isNotBlank() }
                throw AiGatewayHttpException(
                    status,
                    if (providerDetails != null) "$messageText ($providerDetails)" else messageText
                )
            }
            return response?.optString("reply")?.takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("The AI provider returned an empty reply.")
        } finally {
            connection.disconnect()
        }
    }


    /** Returns model-generated PCM audio while keeping the Gemini key on the Worker. */
    fun synthesizeSpeech(baseUrl: String, text: String, voice: String = "Kore"): Pair<ByteArray, Int> {
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        require(text.isNotBlank()) { "Speech text is empty." }
        val endpoint = if (cleanBase.endsWith("/v1/tts")) cleanBase else "$cleanBase/v1/tts"
        val payload = JSONObject().put("text", text.take(3200)).put("voice", voice)
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 20_000
            readTimeout = 50_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
        }
        try {
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val response = runCatching { JSONObject(responseText) }.getOrNull()
            if (status !in 200..299) {
                throw IllegalStateException(response?.optString("error")?.takeIf { it.isNotBlank() } ?: "Voice service returned HTTP $status.")
            }
            val encoded = response?.optString("audioBase64")?.takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("Voice service returned no audio.")
            val mime = response.optString("mimeType", "audio/pcm;rate=24000")
            val rate = Regex("rate=(\\d+)").find(mime)?.groupValues?.getOrNull(1)?.toIntOrNull() ?: 24000
            return android.util.Base64.decode(encoded, android.util.Base64.DEFAULT) to rate
        } finally {
            connection.disconnect()
        }
    }

    /**
     * Fails closed unless the gateway advertises the exact read-only research capability.
     * This keeps Android execution aligned with the server's configured tool allowlist.
     */
    internal fun validateWebResearchCapability(registry: JSONObject): String {
        require(registry.optInt("version", -1) == 1) {
            "The gateway returned an unsupported tool registry version."
        }
        val tools = registry.optJSONArray("tools")
            ?: throw IllegalStateException("The gateway tool registry is missing its tools list.")
        val tool = (0 until tools.length()).mapNotNull { tools.optJSONObject(it) }
            .firstOrNull { it.optString("id") == "web_research" }
            ?: throw IllegalStateException("The gateway does not advertise web research.")
        if (!tool.optBoolean("enabled", false)) {
            throw IllegalStateException(
                tool.optString("unavailable_reason").takeIf { it.isNotBlank() }
                    ?: "Read-only web research is not configured on the gateway."
            )
        }
        require(tool.optString("execution_mode") == "read_only" &&
            tool.optString("endpoint") == "/v1/web-agent" &&
            tool.optString("method") == "POST" &&
            tool.optString("provider") in setOf("cloudflare_browser", "tinyfish")
        ) {
            "The gateway returned an invalid or unsafe web research capability."
        }
        return tool.optString("provider")
    }

    private fun requireWebResearchCapability(baseUrl: String) {
        val endpoint = if (baseUrl.endsWith("/v1/tools")) baseUrl else "$baseUrl/v1/tools"
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15_000
            readTimeout = 15_000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            if (status !in 200..299) {
                throw AiGatewayHttpException(status, "Tool discovery returned HTTP $status.")
            }
            val registry = runCatching { JSONObject(body) }.getOrElse {
                throw IllegalStateException("The gateway returned an invalid tool registry.", it)
            }
            validateWebResearchCapability(registry)
        } finally {
            connection.disconnect()
        }
    }

    /** Runs a user-requested read-only browser task through the Worker; provider credentials stay server-side. */
    fun runWebAgent(baseUrl: String, targetUrl: String, goal: String): String {
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        require(targetUrl.trim().startsWith("https://") || targetUrl.trim().startsWith("http://")) {
            "Enter a website address beginning with https:// or http://."
        }
        require(goal.isNotBlank()) { "Describe the browser task first." }
        requireWebResearchCapability(cleanBase)
        val endpoint = if (cleanBase.endsWith("/v1/web-agent")) cleanBase else "$cleanBase/v1/web-agent"
        val payload = JSONObject().put("url", targetUrl.trim()).put("goal", goal.trim())
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 30_000
            readTimeout = 180_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
        }
        try {
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val response = runCatching { JSONObject(responseText) }.getOrNull()
            if (status !in 200..299) {
                val message = response?.optString("error")?.takeIf { it.isNotBlank() }
                    ?: "TinyFish web agent returned HTTP $status."
                val details = response?.optString("details")?.takeIf { it.isNotBlank() }
                throw AiGatewayHttpException(status, if (details != null) "$message $details" else message)
            }
            val result = response?.opt("result")
            if (result is JSONObject) {
                val title = result.optString("title").takeIf { it.isNotBlank() }
                val sourceUrl = result.optString("url").takeIf { it.isNotBlank() }
                val answer = result.optString("answer").takeIf { it.isNotBlank() }
                val pageText = result.optString("pageText").takeIf { it.isNotBlank() }
                val links = result.optJSONArray("links")
                val relatedLinks = links?.let { array ->
                    (0 until minOf(array.length(), 5)).mapNotNull { index ->
                        array.optJSONObject(index)?.let { link ->
                            val label = link.optString("text").ifBlank { link.optString("href") }
                            val href = link.optString("href")
                            if (href.startsWith("https://") || href.startsWith("http://")) "$label — $href" else null
                        }
                    }
                }.orEmpty()
                if (title != null || sourceUrl != null || answer != null || pageText != null) {
                    return buildString {
                        if (title != null) append(title).append('\n')
                        if (sourceUrl != null) append("Source: ").append(sourceUrl).append('\n')
                        if (answer != null) append("\nSummary:\n").append(answer)
                        else if (pageText != null) append("\nExtracted page text:\n").append(pageText.take(5000))
                        if (relatedLinks.isNotEmpty()) {
                            append("\n\nRelated links:\n")
                            relatedLinks.forEach { append("• ").append(it).append('\n') }
                        }
                    }.trim()
                }
                return result.toString(2)
            }
            return when (result) {
                is org.json.JSONArray -> result.toString(2)
                null -> response?.toString(2) ?: "Browser research completed but returned no details."
                else -> result.toString()
            }
        } finally {
            connection.disconnect()
        }
    }

}
