package com.manekdm13.jarvis

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit

class JarvisToolRegistryTest {
    private class ApprovalLedger : JarvisActionApprovalLedger {
        override fun consumeIfValid(
            missionId: String,
            taskId: String,
            actionFingerprint: String,
            nowMillis: Long
        ) = false
    }

    private fun mission(tools: Set<String> = setOf("browser.search")) =
        JarvisAgentMissionScope("mission-tools", true, tools, 100_000L)

    private fun invocation(
        key: String = "request-1",
        fingerprint: String = "sha256:search-1",
        time: Long = 1_000L
    ) = JarvisToolInvocation(mission(), "task-search", key, fingerprint, time)

    private fun definition(
        id: String = "browser.search",
        maxCalls: Int = 10,
        timeout: Long = 1_000L,
        execute: (JSONObject) -> JarvisToolExecution = {
            JarvisToolExecution(JSONObject().put("count", 1), "fixture://search")
        }
    ) = JarvisToolDefinition(
        id = id,
        description = "Search public sources.",
        actionKind = JarvisAgentActionKind.PUBLIC_RESEARCH,
        inputSchema = mapOf("query" to JarvisToolValueType.STRING, "limit" to JarvisToolValueType.INTEGER),
        requiredFields = setOf("query"),
        timeoutMillis = timeout,
        maxCallsPerWindow = maxCalls,
        rateLimitWindowMillis = 60_000L,
        execute = execute
    )

    @Test
    fun validatesRequiredTypesAndRejectsUnknownFieldsBeforeExecution() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            var calls = 0
            registry.register(definition(execute = {
                calls++
                JarvisToolExecution(JSONObject().put("ok", true), "fixture://test")
            }))

            assertFalse(registry.invoke("browser.search", JSONObject(), invocation()).ok)
            assertFalse(registry.invoke(
                "browser.search",
                JSONObject().put("query", 7),
                invocation(key = "request-2")
            ).ok)
            assertFalse(registry.invoke(
                "browser.search",
                JSONObject().put("query", "food").put("admin", true),
                invocation(key = "request-3")
            ).ok)
            assertEquals(0, calls)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun successfulInvocationIncludesSourceAndCachesSameIdempotentRequest() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            var calls = 0
            registry.register(definition(execute = {
                calls++
                JarvisToolExecution(JSONObject().put("items", 3), "https://example.org/search")
            }))
            val input = JSONObject().put("query", "HACCP").put("limit", 5)
            val first = registry.invoke("browser.search", input, invocation())
            val second = registry.invoke("browser.search", JSONObject(input.toString()), invocation())

            assertTrue(first.ok)
            assertTrue(second.ok)
            assertEquals(1, calls)
            assertNotNull(first.provenance)
            assertEquals("https://example.org/search", first.provenance?.source)
            assertEquals(true, second.provenance?.cached)
            assertEquals(3, second.output?.optInt("items"))
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun idempotencyKeyCannotBeReusedForDifferentInput() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            registry.register(definition())
            assertTrue(registry.invoke(
                "browser.search", JSONObject().put("query", "first"), invocation()
            ).ok)
            val replay = registry.invoke(
                "browser.search", JSONObject().put("query", "different"), invocation()
            )
            assertFalse(replay.ok)
            assertTrue(replay.error.orEmpty().contains("different tool input"))
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun idempotencyReplayIsScopedToTheExactTaskAndAction() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            var calls = 0
            registry.register(definition(execute = {
                calls++
                JarvisToolExecution(JSONObject().put("count", calls), "fixture://search")
            }))
            val input = JSONObject().put("query", "HACCP")
            val first = registry.invoke("browser.search", input, invocation())
            val otherTask = registry.invoke(
                "browser.search",
                input,
                invocation().copy(taskId = "task-other", actionFingerprint = "sha256:other-task")
            )

            assertTrue(first.ok)
            assertTrue(otherTask.ok)
            assertEquals(2, calls)
            assertEquals(2, otherTask.output?.optInt("count"))
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun cachedResultCannotBypassFreshApprovalForConsequentialTool() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            var approvalsRemaining = 1
            val ledger = JarvisActionApprovalLedger { _, _, _, _ ->
                if (approvalsRemaining > 0) {
                    approvalsRemaining--
                    true
                } else {
                    false
                }
            }
            val registry = JarvisToolRegistry(ledger, executor)
            var calls = 0
            registry.register(definition().copy(
                actionKind = JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
                execute = {
                    calls++
                    JarvisToolExecution(JSONObject().put("created", true), "fixture://draft")
                }
            ))
            val input = JSONObject().put("query", "draft")
            val first = registry.invoke("browser.search", input, invocation())
            val replay = registry.invoke("browser.search", input, invocation())

            assertTrue(first.ok)
            assertFalse(replay.ok)
            assertTrue(replay.error.orEmpty().contains("fresh approval"))
            assertEquals(1, calls)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun unknownOrOutOfScopeToolsFailClosed() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            registry.register(definition())
            assertFalse(registry.invoke(
                "browser.delete", JSONObject().put("query", "x"), invocation()
            ).ok)
            assertFalse(registry.invoke(
                "browser.search",
                JSONObject().put("query", "x"),
                invocation().copy(mission = mission(setOf("files.read")))
            ).ok)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun rateLimitStopsCallsWithinConfiguredWindow() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            var clock = 1_000L
            val registry = JarvisToolRegistry(ApprovalLedger(), executor) { clock }
            registry.register(definition(maxCalls = 1))
            assertTrue(registry.invoke(
                "browser.search", JSONObject().put("query", "first"), invocation()
            ).ok)
            val limited = registry.invoke(
                "browser.search",
                JSONObject().put("query", "second"),
                invocation(key = "request-2", fingerprint = "sha256:search-2")
            )
            assertFalse(limited.ok)
            clock += 60_001L
            assertTrue(registry.invoke(
                "browser.search",
                JSONObject().put("query", "third"),
                invocation(key = "request-3", fingerprint = "sha256:search-3", time = clock)
            ).ok)
        } finally {
            executor.shutdownNow()
        }
    }

    @Test
    fun timeoutIsReportedAsFailureAndDoesNotCacheSuccess() {
        val executor = Executors.newSingleThreadExecutor()
        try {
            val registry = JarvisToolRegistry(ApprovalLedger(), executor)
            registry.register(definition(timeout = 20L, execute = {
                Thread.sleep(500L)
                JarvisToolExecution(JSONObject().put("late", true), "fixture://late")
            }))
            val result = registry.invoke(
                "browser.search", JSONObject().put("query", "slow"), invocation()
            )
            assertFalse(result.ok)
            assertTrue(result.error.orEmpty().contains("timed out"))
        } finally {
            executor.shutdownNow()
            executor.awaitTermination(1, TimeUnit.SECONDS)
        }
    }
}
