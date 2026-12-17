package com.manekdm13.jarvis

import org.json.JSONArray
import org.json.JSONObject
import java.security.MessageDigest
import java.util.ArrayDeque
import java.util.concurrent.ExecutorService
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException

/** Supported input types for the deliberately small, strict tool-schema contract. */
internal enum class JarvisToolValueType {
    STRING, BOOLEAN, INTEGER, NUMBER, OBJECT, ARRAY
}

internal data class JarvisToolProvenance(
    val toolId: String,
    val idempotencyKey: String,
    val startedAtMillis: Long,
    val completedAtMillis: Long,
    val source: String,
    val cached: Boolean = false
)

internal data class JarvisToolExecution(
    val output: JSONObject,
    val source: String
)

internal data class JarvisToolResult(
    val ok: Boolean,
    val output: JSONObject? = null,
    val error: String? = null,
    val provenance: JarvisToolProvenance? = null
)

internal data class JarvisToolDefinition(
    val id: String,
    val description: String,
    val actionKind: JarvisAgentActionKind,
    val inputSchema: Map<String, JarvisToolValueType>,
    val requiredFields: Set<String>,
    val timeoutMillis: Long = 15_000,
    val maxCallsPerWindow: Int = 30,
    val rateLimitWindowMillis: Long = 60_000,
    val execute: (JSONObject) -> JarvisToolExecution
) {
    init {
        require(id.matches(Regex("[a-z][a-z0-9_.-]{1,79}")))
        require(description.isNotBlank())
        require(requiredFields.all { it in inputSchema })
        require(timeoutMillis in 1..120_000)
        require(maxCallsPerWindow in 1..10_000)
        require(rateLimitWindowMillis in 1_000..3_600_000)
    }
}

internal data class JarvisToolInvocation(
    val mission: JarvisAgentMissionScope,
    val taskId: String,
    val idempotencyKey: String,
    val actionFingerprint: String,
    val nowMillis: Long
)

/**
 * Shared, fail-closed execution boundary for specialist tools.
 *
 * Registration is explicit. Unknown tools, malformed inputs, out-of-scope actions,
 * expired approvals, rate-limit excesses, and timeouts never become successful results.
 * Successful results are cached by tool + idempotency key + canonical input digest.
 */
internal data class JarvisToolRegistryCachedExecution(
    val inputDigest: String,
    val result: JarvisToolResult? = null,
    val inProgress: Boolean = false
)

internal data class JarvisToolRegistrySnapshot(
    val rateWindows: Map<String, List<Long>> = emptyMap(),
    val idempotency: Map<String, JarvisToolRegistryCachedExecution> = emptyMap()
)

internal interface JarvisToolRegistryStateStore {
    fun load(): JarvisToolRegistrySnapshot
    fun save(snapshot: JarvisToolRegistrySnapshot): Boolean
}

internal class InMemoryJarvisToolRegistryStateStore : JarvisToolRegistryStateStore {
    private var snapshot = JarvisToolRegistrySnapshot()
    @Synchronized override fun load() = snapshot
    @Synchronized override fun save(snapshot: JarvisToolRegistrySnapshot): Boolean {
        this.snapshot = snapshot
        return true
    }
}

internal class JarvisToolRegistry(
    private val approvals: JarvisActionApprovalLedger,
    private val executor: ExecutorService,
    private val now: () -> Long = System::currentTimeMillis,
    private val stateStore: JarvisToolRegistryStateStore = InMemoryJarvisToolRegistryStateStore()
) {
    private val definitions = linkedMapOf<String, JarvisToolDefinition>()
    private val rateWindows = mutableMapOf<String, ArrayDeque<Long>>()
    private val idempotency = mutableMapOf<String, JarvisToolRegistryCachedExecution>()
    private var stateAvailable = true

    init {
        val snapshot = try { stateStore.load() } catch (_: Exception) {
            stateAvailable = false
            JarvisToolRegistrySnapshot()
        }
        snapshot.rateWindows.forEach { (tool, timestamps) ->
            rateWindows[tool] = ArrayDeque(timestamps.takeLast(MAX_RATE_EVENTS_PER_TOOL))
        }
        snapshot.idempotency.forEach { (key, value) -> idempotency[key] = value }
    }

    @Synchronized
    private fun persistState(): Boolean {
        if (!stateAvailable) return false
        val snapshot = JarvisToolRegistrySnapshot(
            rateWindows = rateWindows.mapValues { it.value.toList() },
            idempotency = idempotency.toMap()
        )
        val saved = runCatching { stateStore.save(snapshot) }.getOrDefault(false)
        if (!saved) stateAvailable = false
        return saved
    }

    private fun releaseReservation(cacheKey: String) {
        idempotency.remove(cacheKey)
        persistState()
    }

    private fun pruneCompletedCache() {
        val completed = idempotency.filterValues { !it.inProgress && it.result != null }
            .entries.sortedBy { it.value.result?.provenance?.completedAtMillis ?: 0L }
        if (completed.size > MAX_CACHED_RESULTS) {
            completed.take(completed.size - MAX_CACHED_RESULTS).forEach { idempotency.remove(it.key) }
        }
    }

    private companion object {
        const val MAX_CACHED_RESULTS = 256
        const val MAX_RATE_EVENTS_PER_TOOL = 1_000
    }

    @Synchronized
    fun register(definition: JarvisToolDefinition) {
        require(definitions.putIfAbsent(definition.id, definition) == null) {
            "A tool with this ID is already registered."
        }
    }

    @Synchronized
    fun registeredToolIds(): Set<String> = definitions.keys.toSet()

    @Synchronized
    fun invoke(
        toolId: String,
        input: JSONObject,
        invocation: JarvisToolInvocation
    ): JarvisToolResult {
        val definition = definitions[toolId] ?: return failure("Unknown tool: " + toolId)
        if (invocation.taskId.isBlank() || invocation.idempotencyKey.isBlank()) {
            return failure("Task ID and idempotency key are required.")
        }
        val validationError = validateInput(definition, input)
        if (validationError != null) return failure(validationError)
        if (!stateAvailable) return failure("Durable tool state is unavailable; execution is blocked.")

        val digest = digest(toolId + "|" + canonical(input))
        val action = JarvisAgentAction(
            missionId = invocation.mission.missionId,
            taskId = invocation.taskId,
            toolId = definition.id,
            kind = definition.actionKind,
            actionFingerprint = invocation.actionFingerprint.ifBlank { digest }
        )
        val authorization = JarvisAgentActionAuthorization.authorize(
            invocation.mission, action, invocation.nowMillis, approvals
        )
        if (authorization.decision != JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION) {
            return failure(authorization.reason)
        }

        // Scope the durable key to its mission so one mission cannot retrieve another
        // mission's cached result merely by reusing a caller-controlled idempotency key.
        val cacheKey = invocation.mission.missionId + "|" + toolId + "|" + invocation.idempotencyKey
        val cached = idempotency[cacheKey]
        if (cached != null) {
            if (cached.inputDigest != digest) return failure("Idempotency key was reused with a different tool input.")
            if (cached.inProgress || cached.result == null) {
                return failure("A previous execution with this key has an unknown outcome; replay is blocked.")
            }
            val previous = cached.result
            return previous.copy(
                output = previous.output?.let { JSONObject(it.toString()) },
                provenance = previous.provenance?.copy(cached = true)
            )
        }

        val timestamp = now()
        val queue = rateWindows.getOrPut(definition.id) { ArrayDeque() }
        while (queue.isNotEmpty() && timestamp - queue.first() >= definition.rateLimitWindowMillis) queue.removeFirst()
        if (queue.size >= definition.maxCallsPerWindow) {
            return failure("Tool rate limit exceeded; retry after the current window.")
        }
        queue.addLast(timestamp)
        while (queue.size > MAX_RATE_EVENTS_PER_TOOL) queue.removeFirst()

        // Commit an in-flight reservation before executing. A crash after an external
        // side effect but before result persistence must never silently replay the action.
        idempotency[cacheKey] = JarvisToolRegistryCachedExecution(digest, null, true)
        if (!persistState()) {
            return failure("Could not durably reserve this tool execution; nothing was started.")
        }

        val started = now()
        val future = try {
            executor.submit<JarvisToolExecution> { definition.execute(JSONObject(input.toString())) }
        } catch (error: RuntimeException) {
            releaseReservation(cacheKey)
            return failure("Tool executor is unavailable: " + (error.message ?: "unknown error"))
        }
        val execution = try {
            future.get(definition.timeoutMillis, TimeUnit.MILLISECONDS)
        } catch (_: TimeoutException) {
            future.cancel(true)
            return failure("Tool timed out after " + definition.timeoutMillis +
                " ms; replay is blocked pending recovery.")
        } catch (error: Exception) {
            future.cancel(true)
            releaseReservation(cacheKey)
            return failure("Tool execution failed: " +
                (error.cause?.message ?: error.message ?: "unknown error"))
        }

        val result = JarvisToolResult(
            ok = true,
            output = JSONObject(execution.output.toString()),
            provenance = JarvisToolProvenance(
                toolId = definition.id,
                idempotencyKey = invocation.idempotencyKey,
                startedAtMillis = started,
                completedAtMillis = now(),
                source = execution.source.ifBlank { "tool:" + definition.id }
            )
        )
        idempotency[cacheKey] = JarvisToolRegistryCachedExecution(digest, result, false)
        pruneCompletedCache()
        if (!persistState()) {
            idempotency[cacheKey] = JarvisToolRegistryCachedExecution(digest, null, true)
            return failure("Tool completed, but its result could not be durably recorded; replay is blocked.")
        }
        return result
    }

    private fun validateInput(definition: JarvisToolDefinition, input: JSONObject): String? {
        val keys = input.keys().asSequence().toSet()
        val unknown = keys - definition.inputSchema.keys
        if (unknown.isNotEmpty()) return "Unexpected input fields: ${unknown.sorted().joinToString(", ")}."
        val missing = definition.requiredFields - keys
        if (missing.isNotEmpty()) return "Missing required input fields: ${missing.sorted().joinToString(", ")}."
        for ((key, expected) in definition.inputSchema) {
            if (!input.has(key) || input.isNull(key)) continue
            val value = input.get(key)
            val valid = when (expected) {
                JarvisToolValueType.STRING -> value is String
                JarvisToolValueType.BOOLEAN -> value is Boolean
                JarvisToolValueType.INTEGER -> value is Int || value is Long
                JarvisToolValueType.NUMBER -> value is Number
                JarvisToolValueType.OBJECT -> value is JSONObject
                JarvisToolValueType.ARRAY -> value is JSONArray
            }
            if (!valid) return "Input field '$key' must be $expected."
        }
        return null
    }

    @Synchronized
    private fun allowRate(definition: JarvisToolDefinition, timestamp: Long): Boolean {
        val queue = rateWindows.getOrPut(definition.id) { ArrayDeque() }
        while (queue.isNotEmpty() && timestamp - queue.first() >= definition.rateLimitWindowMillis) {
            queue.removeFirst()
        }
        if (queue.size >= definition.maxCallsPerWindow) return false
        queue.addLast(timestamp)
        return true
    }

    private fun canonical(input: JSONObject): String =
        input.keys().asSequence().sorted().joinToString(prefix = "{", postfix = "}") { key ->
            JSONObject.quote(key) + ":" + input.get(key).toString()
        }

    private fun digest(value: String): String =
        MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }

    private fun failure(message: String) = JarvisToolResult(ok = false, error = message)
}
