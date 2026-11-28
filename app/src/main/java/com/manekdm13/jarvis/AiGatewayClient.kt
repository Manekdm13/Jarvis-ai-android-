package com.manekdm13.jarvis

import org.json.JSONObject
import java.net.HttpURLConnection
import java.net.URL

internal object AiGatewayClient {
    /** Verifies the saved bearer token against the protected gateway diagnostics endpoint. */
    fun checkHealth(baseUrl: String, token: String): String {
        val cleanToken = token.replace(Regex("[\\s\\uFEFF]+"), "").removeSurrounding("\"").removeSurrounding("'")
        require(cleanToken.isNotBlank()) { "Enter your private gateway access token in JARVIS settings." }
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
            setRequestProperty("Authorization", "Bearer $cleanToken")
        }
        try {
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val json = runCatching { JSONObject(body) }.getOrNull()
            if (status == 401) return "Gateway reached, but the saved app token was rejected. Check that it matches JARVIS_APP_TOKEN."
            if (status !in 200..299) {
                val detail = json?.optString("error")?.takeIf { it.isNotBlank() }
                return detail ?: "Authenticated gateway check returned HTTP $status."
            }
            if (json == null || !json.optBoolean("ok", false) || !json.optBoolean("authenticated", false)) {
                return "Gateway responded, but did not confirm authenticated access."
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
            return "Authenticated gateway check succeeded. $providerStatus $browserStatus"
        } finally {
            connection.disconnect()
        }
    }

    fun reply(baseUrl: String, token: String, message: String, history: String, specialistId: String? = null): String {
        require(token.isNotBlank()) { "Enter your private gateway access token in JARVIS settings." }
        val cleanToken = token.replace(Regex("[\\s\\uFEFF]+"), "").removeSurrounding("\"").removeSurrounding("'")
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
            setRequestProperty("Authorization", "Bearer $cleanToken")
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
                throw IllegalStateException(
                    if (providerDetails != null) "$messageText ($providerDetails)" else messageText
                )
            }
            return response?.optString("reply")?.takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("The AI provider returned an empty reply.")
        } finally {
            connection.disconnect()
        }
    }

    /** Runs a user-requested browser task through the authenticated Worker; TinyFish credentials stay server-side. */
    fun runWebAgent(baseUrl: String, token: String, targetUrl: String, goal: String): String {
        require(token.isNotBlank()) { "Enter your private gateway access token in JARVIS settings." }
        val cleanToken = token.replace(Regex("[\\s\\uFEFF]+"), "").removeSurrounding("\"").removeSurrounding("'")
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        require(targetUrl.trim().startsWith("https://") || targetUrl.trim().startsWith("http://")) {
            "Enter a website address beginning with https:// or http://."
        }
        require(goal.isNotBlank()) { "Describe the browser task first." }
        val endpoint = if (cleanBase.endsWith("/v1/web-agent")) cleanBase else "$cleanBase/v1/web-agent"
        val payload = JSONObject().put("url", targetUrl.trim()).put("goal", goal.trim())
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 30_000
            readTimeout = 180_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Authorization", "Bearer $cleanToken")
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
                throw IllegalStateException(if (details != null) "$message $details" else message)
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
                        if (title != null) append(title).append('\\n')
                        if (sourceUrl != null) append("Source: ").append(sourceUrl).append('\\n')
                        if (answer != null) append("\\nSummary:\\n").append(answer)
                        else if (pageText != null) append("\\nExtracted page text:\\n").append(pageText.take(5000))
                        if (relatedLinks.isNotEmpty()) {
                            append("\\n\\nRelated links:\\n")
                            relatedLinks.forEach { append("• ").append(it).append('\\n') }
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
