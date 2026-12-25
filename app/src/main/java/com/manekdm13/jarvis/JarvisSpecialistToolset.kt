package com.manekdm13.jarvis

import org.json.JSONObject
import java.io.Closeable
import java.net.URLEncoder
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

/**
 * First production specialist adapter: performs real, read-only web research through
 * the configured Worker browser provider, then returns source-bearing evidence to chat.
 *
 * The registry is the execution boundary; no browser action is exposed as successful
 * unless the Worker returns a successful result. Search is read-only and requires the
 * user to explicitly submit a research request in the Research Lab.
 */
internal class JarvisSpecialistToolset(
    private val browserResearch: (gatewayUrl: String, targetUrl: String, goal: String) -> String,
    private val localPythonRuntime: JarvisLocalPythonRuntime? = null,
    private val executor: java.util.concurrent.ExecutorService = Executors.newSingleThreadExecutor { task ->
        Thread(task, "jarvis-specialist-tools").apply { isDaemon = true }
    }
) : Closeable {
    private val registry = JarvisToolRegistry(
        approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
        executor = executor
    )

    init {
        registry.register(
            JarvisToolDefinition(
                id = "browser.research",
                description = "Read-only web research using the configured browser provider.",
                actionKind = JarvisAgentActionKind.PUBLIC_RESEARCH,
                inputSchema = mapOf(
                    "gatewayUrl" to JarvisToolValueType.STRING,
                    "url" to JarvisToolValueType.STRING,
                    "goal" to JarvisToolValueType.STRING
                ),
                requiredFields = setOf("gatewayUrl", "url", "goal"),
                timeoutMillis = 120_000,
                maxCallsPerWindow = 10,
                rateLimitWindowMillis = 60_000
            ) { input ->
                val gateway = input.getString("gatewayUrl").trim()
                val target = input.getString("url").trim()
                val goal = input.getString("goal").trim()
                require(gateway.startsWith("https://")) { "A configured HTTPS AI gateway is required." }
                require(target.startsWith("https://")) { "Research target must use HTTPS." }
                require(goal.isNotBlank()) { "Research goal cannot be blank." }
                val evidence = browserResearch(gateway, target, goal)
                require(evidence.isNotBlank()) { "Browser provider returned no research evidence." }
                JarvisToolExecution(
                    output = JSONObject().put("research", evidence),
                    source = target
                )
            }
        )

        localPythonRuntime?.let { runtime ->
            registry.register(
                JarvisToolDefinition(
                    id = "local.calculate",
                    description = "Evaluate a bounded arithmetic expression on this Android device using embedded Python.",
                    actionKind = JarvisAgentActionKind.RUN_VALIDATION,
                    inputSchema = mapOf("expression" to JarvisToolValueType.STRING),
                    requiredFields = setOf("expression"),
                    timeoutMillis = 5_000,
                    maxCallsPerWindow = 30,
                    rateLimitWindowMillis = 60_000
                ) { input ->
                    val result = runtime.calculate(input.getString("expression"))
                    JarvisToolExecution(
                        output = JSONObject()
                            .put("value", result.optString("value"))
                            .put("resultType", result.optString("result_type"))
                            .put("engine", result.optString("engine")),
                        source = result.optString("engine", "embedded-python")
                    )
                }
            )
        }
    }

    fun calculate(expression: String, nowMillis: Long = System.currentTimeMillis()): JarvisToolResult {
        val cleanExpression = expression.trim()
        if (cleanExpression.isBlank()) return JarvisToolResult(ok = false, error = "Calculation expression cannot be blank.")
        if (cleanExpression.length > 256) return JarvisToolResult(ok = false, error = "Calculation expression is too long.")
        if (localPythonRuntime == null) return JarvisToolResult(ok = false, error = "Embedded Python runtime is not configured.")
        val digest = MessageDigest.getInstance("SHA-256")
            .digest(cleanExpression.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        return registry.invoke(
            toolId = "local.calculate",
            input = JSONObject().put("expression", cleanExpression),
            invocation = JarvisToolInvocation(
                mission = JarvisAgentMissionScope(
                    missionId = "local-computation-$digest",
                    approved = true,
                    allowedToolIds = setOf("local.calculate"),
                    expiresAtMillis = nowMillis + 30_000
                ),
                taskId = "calculation-$digest",
                idempotencyKey = digest,
                actionFingerprint = "sha256:$digest",
                nowMillis = nowMillis
            )
        )
    }

    fun research(gatewayUrl: String, question: String, nowMillis: Long = System.currentTimeMillis()): JarvisToolResult {
        val cleanQuestion = question.trim()
        if (cleanQuestion.isBlank()) return JarvisToolResult(ok = false, error = "Research question cannot be blank.")
        if (cleanQuestion.length > 1_200) {
            return JarvisToolResult(ok = false, error = "Research question is too long; keep it under 1,200 characters.")
        }
        val gateway = gatewayUrl.trim()
        if (!gateway.startsWith("https://")) {
            return JarvisToolResult(ok = false, error = "Configure an HTTPS AI gateway before starting web research.")
        }
        val queryUrl = "https://www.google.com/search?q=" +
            URLEncoder.encode(cleanQuestion, StandardCharsets.UTF_8.name())
        val digest = MessageDigest.getInstance("SHA-256")
            .digest((gateway + "|" + queryUrl + "|" + cleanQuestion).toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
        val missionId = "public-research-$digest"
        val taskId = "research-$digest"
        return registry.invoke(
            toolId = "browser.research",
            input = JSONObject()
                .put("gatewayUrl", gateway)
                .put("url", queryUrl)
                .put("goal", "Research this question using reliable sources. Extract key findings, publication dates where visible, and direct source URLs. Do not guess or fabricate evidence: $cleanQuestion"),
            invocation = JarvisToolInvocation(
                mission = JarvisAgentMissionScope(
                    missionId = missionId,
                    approved = true,
                    allowedToolIds = setOf("browser.research"),
                    expiresAtMillis = nowMillis + 180_000
                ),
                taskId = taskId,
                idempotencyKey = digest,
                actionFingerprint = "sha256:$digest",
                nowMillis = nowMillis
            )
        )
    }

    override fun close() {
        executor.shutdownNow()
        executor.awaitTermination(1, TimeUnit.SECONDS)
    }
}
