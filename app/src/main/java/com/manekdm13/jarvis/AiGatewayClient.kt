package com.manekdm13.jarvis

import android.annotation.SuppressLint
import android.content.Context
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.InputStream
import java.net.HttpURLConnection
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.net.URL

/** Structured Worker response used when Brain identifies a missing capability. */
internal data class GatewayChatResponse(
    val reply: String,
    val capabilityAssessment: JSONObject?,
    val strategy: String?,
    val missionCompleted: Boolean?,
    val missionTools: List<String>,
    val capabilityGaps: List<String>
)

/** HTTP failure returned by the AI gateway, with an explicit retry policy. */
internal class AiGatewayHttpException(
    val statusCode: Int,
    message: String
) : IllegalStateException(message) {
    val isRetryable: Boolean
        get() = statusCode == 408 || statusCode == 425 || statusCode == 429 || statusCode in 500..599
}

/**
 * Read a response with a strict byte cap. An oversized reply after a
 * consequential action requires reconciliation, not an unbounded read/retry.
 */
internal fun readBoundedGatewayResponse(stream: InputStream?, maxBytes: Int): String {
    require(maxBytes > 0) { "Gateway response limit must be positive." }
    if (stream == null) return ""
    val output = ByteArrayOutputStream(minOf(maxBytes, 4096))
    stream.use { input ->
        val buffer = ByteArray(4096)
        var total = 0
        while (true) {
            val read = input.read(buffer)
            if (read < 0) break
            if (read == 0) continue
            if (read > maxBytes - total) {
                throw IllegalStateException(
                    "Gateway response exceeded the $maxBytes-byte safety limit. Reconcile the action before retrying."
                )
            }
            output.write(buffer, 0, read)
            total += read
        }
    }
    return try {
        Charsets.UTF_8.newDecoder()
            .onMalformedInput(CodingErrorAction.REPORT)
            .onUnmappableCharacter(CodingErrorAction.REPORT)
            .decode(ByteBuffer.wrap(output.toByteArray()))
            .toString()
    } catch (error: Exception) {
        throw IllegalStateException("Gateway response was not valid UTF-8.", error)
    }
}

@SuppressLint("StaticFieldLeak") // configure() stores only context.applicationContext, never an Activity.
internal object AiGatewayClient {
    private const val MAX_HEALTH_RESPONSE_BYTES = 64 * 1024
    private const val MAX_GATEWAY_JSON_RESPONSE_BYTES = 2 * 1024 * 1024
    private const val MAX_MISSION_STATUS_RESPONSE_BYTES = 6 * 1024 * 1024
    private const val MAX_TTS_RESPONSE_BYTES = 18 * 1024 * 1024
    private const val MAX_OWNER_ACTION_RESPONSE_BYTES = 64 * 1024
    @Volatile private var pairedDeviceSigner: JarvisDevicePairingClient? = null
    @Volatile private var applicationContext: Context? = null

    fun configure(context: Context) {
        val app = context.applicationContext
        applicationContext = app
        pairedDeviceSigner = JarvisDevicePairingClient(app)
    }

    /** Establish the socket under the mode gate; never wait for a remote response while holding it. */
    private fun connectAdmittedNetworkRequest(operation: String, connection: HttpURLConnection) {
        val app = applicationContext ?: throw IllegalStateException("JARVIS gateway client is not initialized.")
        JarvisAiModePreferences.connectAdmittedNetworkRequest(app, operation, connection)
    }

    private fun requireAdmittedNetworkRequest(operation: String, connection: HttpURLConnection) {
        val app = applicationContext ?: throw IllegalStateException("JARVIS gateway client is not initialized.")
        JarvisAiModePreferences.requireNetworkRequestAdmitted(app, operation, connection)
    }

    private fun requireNetworkAllowed(operation: String) {
        val app = applicationContext
            ?: throw IllegalStateException("JARVIS gateway client is not initialized.")
        JarvisAiModePreferences.requireNetworkAllowed(app, operation)
    }

    private fun signedHeaders(method: String, path: String, body: String): Map<String, String> {
        requireNetworkAllowed("Authenticated gateway requests")
        return (pairedDeviceSigner
            ?: throw IllegalStateException("JARVIS paired-device authentication is not initialized."))
            .signGatewayRequest(method, path, body)
    }

    /** Checks the public, IP-rate-limited gateway without a user-managed secret. */
    fun checkHealth(baseUrl: String): String {
        requireNetworkAllowed("Gateway health checks")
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
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = readBoundedGatewayResponse(stream, MAX_HEALTH_RESPONSE_BYTES)
            val json = runCatching { JSONObject(body) }.getOrNull()
            if (status == 401) return "Gateway rejected this request. Pair this Android installation with an enrolled JARVIS device."
            if (status !in 200..299) {
                val detail = json?.optString("error")?.takeIf { it.isNotBlank() }
                return detail ?: "Gateway health check returned HTTP $status."
            }
            if (json == null || !json.optBoolean("ok", false) || !json.optBoolean("authenticationRequired", false)) {
                return "Gateway responded, but did not confirm paired-device authentication."
            }
            val providers = json.optJSONObject("providers")
            val configured = listOf("openai", "gemini", "groq", "workers_ai", "grok")
                .filter { providers?.optBoolean(it, false) == true }
            val providerStatus = if (configured.isEmpty()) "No AI providers are configured." else "Configured AI providers: " + configured.joinToString(", ") + "."
            val browserStatus = when {
                providers?.optBoolean("cloudflare_browser", false) == true -> "Cloudflare Browser is configured."
                else -> "No browser provider is configured."
            }
            return "Public gateway health is reachable and reports paired-device authentication is required. This check does not verify that this Android installation is paired or that a signed request succeeds. $providerStatus $browserStatus"
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    fun reply(baseUrl: String, message: String, history: String, specialistId: String? = null): String =
        chat(baseUrl, message, history, specialistId).reply

    /** Preserves the structured capability inventory returned by Brain for approval-gated acquisition. */
    fun chat(baseUrl: String, message: String, history: String, specialistId: String? = null): GatewayChatResponse {
        requireNetworkAllowed("Online AI chat")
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
            signedHeaders("POST", "/v1/chat", payload.toString()).forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = readBoundedGatewayResponse(stream, MAX_GATEWAY_JSON_RESPONSE_BYTES)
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
            val reply = response?.optString("reply")?.takeIf { it.isNotBlank() }
                ?: throw IllegalStateException("The AI provider returned an empty reply.")
            val capabilityAssessment = response?.optJSONObject("capabilityAssessment")
            val mission = response?.optJSONObject("mission")
            val missionResults = mission?.optJSONArray("results")
            val missionTools = missionResults?.let { results ->
                (0 until results.length()).mapNotNull { index ->
                    results.optJSONObject(index)?.takeIf { it.optBoolean("ok", false) }
                        ?.optString("tool")?.takeIf { it.isNotBlank() }
                }
            }.orEmpty()
            val capabilityGaps = capabilityAssessment?.optJSONArray("capabilityGaps")?.let { gaps ->
                (0 until gaps.length()).mapNotNull { index ->
                    gaps.optJSONObject(index)?.optString("capability")?.takeIf { it.isNotBlank() }
                }
            }.orEmpty()
            return GatewayChatResponse(
                reply = reply,
                capabilityAssessment = capabilityAssessment,
                strategy = response?.optString("strategy")?.takeIf { it.isNotBlank() },
                missionCompleted = mission?.optBoolean("completed"),
                missionTools = missionTools,
                capabilityGaps = capabilityGaps
            )
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }



    /** Creates the same owner-scoped mission in the canonical D1 ledger and durable Workflow. */
    fun createCanonicalMission(baseUrl: String, mission: JarvisSelfImprovementMission): JSONObject {
        requireNetworkAllowed("Canonical mission creation")
        require(mission.approvedByUser) { "An explicitly approved mission is required." }
        require(mission.expiresAtMillis > System.currentTimeMillis()) { "Mission approval has expired." }
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        val tasks = JSONArray()
        fun addTask(
            id: String, specialist: String, dependencies: List<String>,
            postcondition: String, risk: String
        ) {
            tasks.put(JSONObject()
                .put("id", id)
                .put("specialist_id", specialist)
                .put("depends_on", JSONArray(dependencies))
                .put("input_schema", JSONObject().put("type", "object").put("additionalProperties", false))
                .put("postcondition", postcondition)
                .put("risk", risk))
        }
        addTask("evaluate", "improvement.evaluator", emptyList(),
            "Persist a measurable weakness supported by actual system or test evidence.", "low")
        addTask("research", "research.specialist", listOf("evaluate"),
            "Persist traceable research references and a bounded implementation proposal.", "low")
        addTask("implement", "self_improvement.executor", listOf("research"),
            "Produce a scoped candidate patch that passes the independent pre-test review.", "high")
        addTask("capability", "capability.growth", listOf("implement"),
            "Persist a digest-pinned capability artifact and its isolated validation evidence.", "high")
        addTask("specialists", "specialist.coordinator", listOf("capability"),
            "Complete dependent specialist tasks with validated handoffs and postconditions.", "high")
        addTask("acceptance", "validation.specialist", listOf("specialists"),
            "Verify the final artifact, recovery evidence, and reusable capability record.", "high")
        val payload = JSONObject()
            .put("mission_id", mission.id)
            .put("objective", mission.goal)
            .put("plan", tasks)
            .put("capability_requirements", JSONArray(listOf(
                "self_improvement.evidence_evaluator",
                "capability_growth.verified_artifacts",
                "specialist_execution.typed_handoffs",
                "execution.firecracker_qualified_host"
            )))
            .put("resource_limits", JSONObject()
                .put("max_attempts", 3)
                .put("max_wall_seconds", mission.maxBuildMinutes.coerceAtMost(60) * 60)
                .put("max_parallel_tasks", 2)
                .put("max_output_bytes", 5_000_000))
            .put("allowed_paths", JSONArray(mission.allowedPaths.sorted()))
            .put("retry_budget", 2)
        val connection = (URL("$cleanBase/v1/missions/create").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 20_000
            readTimeout = 30_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            signedHeaders("POST", "/v1/missions/create", payload.toString()).forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = readBoundedGatewayResponse(stream, MAX_GATEWAY_JSON_RESPONSE_BYTES)
            val response = runCatching { JSONObject(body) }.getOrNull()
            if (status !in 200..299) {
                throw AiGatewayHttpException(status, response?.optString("error")?.takeIf { it.isNotBlank() }
                    ?: "Canonical mission creation returned HTTP $status.")
            }
            val confirmedResponse = response
                ?: throw IllegalStateException("Gateway returned an unreadable canonical mission response.")
            require(confirmedResponse.optBoolean("ok", false) &&
                confirmedResponse.optString("missionId") == mission.id &&
                !confirmedResponse.optBoolean("executionEnabled", true)) {
                "Gateway did not confirm the expected persisted, execution-disabled mission."
            }
            return confirmedResponse
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Reads canonical progress; the Worker scopes the result to this paired Android device. */
    fun getCanonicalMissionStatus(baseUrl: String, missionId: String): JSONObject {
        requireNetworkAllowed("Canonical mission status")
        require(missionId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,99}"))) { "Mission ID is invalid." }
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        val payload = JSONObject().put("mission_id", missionId)
        val connection = (URL("$cleanBase/v1/missions/status").openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15_000
            readTimeout = 20_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            signedHeaders("POST", "/v1/missions/status", payload.toString()).forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val body = readBoundedGatewayResponse(stream, MAX_MISSION_STATUS_RESPONSE_BYTES)
            val response = runCatching { JSONObject(body) }.getOrNull()
            if (status !in 200..299) {
                throw AiGatewayHttpException(status, response?.optString("error")?.takeIf { it.isNotBlank() }
                    ?: "Canonical mission status returned HTTP $status.")
            }
            val confirmedResponse = response
                ?: throw IllegalStateException("Gateway returned an unreadable mission status response.")
            require(confirmedResponse.optBoolean("ok", false)) { "Gateway returned an invalid mission status response." }
            return confirmedResponse
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Sends an owner-signed exact tool action over the already paired Android device channel. */
    fun executeOwnerApprovedAction(baseUrl: String, signedApproval: JSONObject): JSONObject {
        requireNetworkAllowed("Owner-approved remote actions")
        val cleanBase = baseUrl.trim().trimEnd('/')
        require(cleanBase.startsWith("https://")) { "Enter a valid HTTPS Worker URL in AI gateway URL." }
        val payload = JSONObject(signedApproval.toString())
        val endpoint = "$cleanBase/v1/owner/actions/execute"
        val connection = (URL(endpoint).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 20_000
            readTimeout = 30_000
            instanceFollowRedirects = false
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            signedHeaders("POST", "/v1/owner/actions/execute", payload.toString())
                .forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = readBoundedGatewayResponse(stream, MAX_OWNER_ACTION_RESPONSE_BYTES)
            val response = runCatching { JSONObject(responseText) }.getOrNull()
            if (status !in 200..299) {
                throw AiGatewayHttpException(
                    status,
                    response?.optString("error")?.takeIf { it.isNotBlank() }
                        ?: "Owner-approved tool execution returned HTTP $status."
                )
            }
            val confirmed = response
                ?: throw IllegalStateException("Gateway returned an unreadable owner-action response.")
            require(confirmed.optBoolean("ok", false) &&
                confirmed.optString("tool") == signedApproval.optString("tool_name") &&
                confirmed.optString("approvalId") == signedApproval.optString("approval_id")) {
                "Gateway did not confirm the exact owner-approved tool action."
            }
            return confirmed
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Returns model-generated PCM audio while keeping the Gemini key on the Worker. */
    fun synthesizeSpeech(baseUrl: String, text: String, voice: String = "Kore"): Pair<ByteArray, Int> {
        requireNetworkAllowed("Cloud speech synthesis")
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
            signedHeaders("POST", "/v1/tts", payload.toString()).forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = readBoundedGatewayResponse(stream, MAX_TTS_RESPONSE_BYTES)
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
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Runs a user-requested read-only browser task through the Worker; provider credentials stay server-side. */
    fun runWebAgent(baseUrl: String, targetUrl: String, goal: String): String {
        requireNetworkAllowed("Browser research")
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
            signedHeaders("POST", "/v1/web-agent", payload.toString()).forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Gateway request", connection)
            requireAdmittedNetworkRequest("Gateway request", connection)
            connection.outputStream.use { it.write(payload.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Gateway request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val responseText = readBoundedGatewayResponse(stream, MAX_GATEWAY_JSON_RESPONSE_BYTES)
            val response = runCatching { JSONObject(responseText) }.getOrNull()
            if (status !in 200..299) {
                val message = response?.optString("error")?.takeIf { it.isNotBlank() }
                    ?: "Cloudflare Browser Run returned HTTP $status."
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
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

}
