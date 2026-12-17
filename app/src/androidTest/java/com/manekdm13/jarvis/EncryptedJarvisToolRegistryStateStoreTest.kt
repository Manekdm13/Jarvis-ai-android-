package com.manekdm13.jarvis

import androidx.test.core.app.ApplicationProvider
import android.content.Context
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.security.MessageDigest
import java.util.concurrent.Executors

class EncryptedJarvisToolRegistryStateStoreTest {
    private val context: Context
        get() = ApplicationProvider.getApplicationContext()

    @Test
    fun encryptedStateSurvivesStoreRecreationAndPreservesCompletedResult() {
        context.getSharedPreferences("jarvis_tool_registry_state", Context.MODE_PRIVATE).edit().clear().commit()
        val store = EncryptedJarvisToolRegistryStateStore(context)
        val result = JarvisToolResult(
            ok = true,
            output = JSONObject().put("value", "persisted"),
            provenance = JarvisToolProvenance("browser.research", "key-1", 10L, 20L, "https://example.org")
        )
        assertTrue(store.save(JarvisToolRegistrySnapshot(
            rateWindows = mapOf("browser.research" to listOf(11L, 12L)),
            idempotency = mapOf("mission-1|browser.research|key-1" to
                JarvisToolRegistryCachedExecution("digest-1", result, false))
        )))

        val recovered = EncryptedJarvisToolRegistryStateStore(context).load()
        assertEquals(listOf(11L, 12L), recovered.rateWindows["browser.research"])
        val cached = recovered.idempotency.getValue("mission-1|browser.research|key-1")
        assertFalse(cached.inProgress)
        assertEquals("persisted", cached.result?.output?.getString("value"))
        assertEquals("https://example.org", cached.result?.provenance?.source)
    }

    @Test
    fun completedResearchIsNotExecutedAgainAfterRegistryRecreation() {
        context.getSharedPreferences("jarvis_tool_registry_state", Context.MODE_PRIVATE).edit().clear().commit()
        val store = EncryptedJarvisToolRegistryStateStore(context)
        var calls = 0
        val executor1 = Executors.newSingleThreadExecutor()
        val firstRegistry = JarvisToolRegistry(
            approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
            executor = executor1,
            stateStore = store
        )
        firstRegistry.register(definition {
            calls++
            JarvisToolExecution(JSONObject().put("answer", "verified"), "https://example.org")
        })
        val first = firstRegistry.invoke("browser.research", input(), invocation())
        assertTrue(first.error.orEmpty(), first.ok)
        executor1.shutdownNow()

        val executor2 = Executors.newSingleThreadExecutor()
        val recoveredRegistry = JarvisToolRegistry(
            approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
            executor = executor2,
            stateStore = EncryptedJarvisToolRegistryStateStore(context)
        )
        recoveredRegistry.register(definition {
            calls++
            JarvisToolExecution(JSONObject().put("answer", "unexpected replay"), "https://example.org")
        })
        val second = recoveredRegistry.invoke("browser.research", input(), invocation())
        assertTrue(second.ok)
        assertTrue(second.provenance?.cached == true)
        assertEquals("verified", second.output?.getString("answer"))
        assertEquals(1, calls)
        executor2.shutdownNow()
    }

    @Test
    fun rateLimitHistorySurvivesRegistryRecreation() {
        context.getSharedPreferences("jarvis_tool_registry_state", Context.MODE_PRIVATE).edit().clear().commit()
        val firstExecutor = Executors.newSingleThreadExecutor()
        val firstRegistry = JarvisToolRegistry(
            approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
            executor = firstExecutor,
            stateStore = EncryptedJarvisToolRegistryStateStore(context)
        )
        firstRegistry.register(definition(maxCalls = 1) {
            JarvisToolExecution(JSONObject().put("answer", "first"), "https://example.org")
        })
        val first = firstRegistry.invoke("browser.research", input(), invocation())
        assertTrue(first.error.orEmpty(), first.ok)
        firstExecutor.shutdownNow()

        val secondExecutor = Executors.newSingleThreadExecutor()
        val secondRegistry = JarvisToolRegistry(
            approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
            executor = secondExecutor,
            stateStore = EncryptedJarvisToolRegistryStateStore(context)
        )
        secondRegistry.register(definition(maxCalls = 1) {
            JarvisToolExecution(JSONObject().put("answer", "must be rate limited"), "https://example.org")
        })
        val second = secondRegistry.invoke("browser.research", input(), invocation(key = "key-2"))
        assertFalse(second.ok)
        assertTrue(second.error.orEmpty().contains("rate limit"))
        secondExecutor.shutdownNow()
    }

    @Test
    fun unresolvedDurableReservationBlocksReplayAfterRestart() {
        context.getSharedPreferences("jarvis_tool_registry_state", Context.MODE_PRIVATE).edit().clear().commit()
        val store = EncryptedJarvisToolRegistryStateStore(context)
        assertTrue(store.save(JarvisToolRegistrySnapshot(
            idempotency = mapOf("mission-1|browser.research|key-1" to
                JarvisToolRegistryCachedExecution(inputDigest(), null, true))
        )))
        var calls = 0
        val executor = Executors.newSingleThreadExecutor()
        val registry = JarvisToolRegistry(
            approvals = JarvisActionApprovalLedger { _, _, _, _ -> false },
            executor = executor,
            stateStore = EncryptedJarvisToolRegistryStateStore(context)
        )
        registry.register(definition {
            calls++
            JarvisToolExecution(JSONObject().put("answer", "must not run"), "https://example.org")
        })
        val blocked = registry.invoke("browser.research", input(), invocation())
        assertFalse(blocked.ok)
        assertTrue(blocked.error.orEmpty().contains("unknown outcome"))
        assertEquals(0, calls)
        executor.shutdownNow()
    }

    private fun definition(maxCalls: Int = 30, execute: () -> JarvisToolExecution) = JarvisToolDefinition(
        id = "browser.research",
        description = "Read-only research fixture.",
        actionKind = JarvisAgentActionKind.PUBLIC_RESEARCH,
        inputSchema = mapOf("query" to JarvisToolValueType.STRING),
        requiredFields = setOf("query"),
        maxCallsPerWindow = maxCalls,
        execute = { execute() }
    )

    private fun input() = JSONObject().put("query", "same research question")

    private fun inputDigest(): String {
        val canonicalInput = "{\"query\":same research question}"
        return MessageDigest.getInstance("SHA-256")
            .digest(("browser.research|" + canonicalInput).toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(it) }
    }

    private fun invocation(key: String = "key-1") = JarvisToolInvocation(
        mission = JarvisAgentMissionScope(
            missionId = "mission-1",
            approved = true,
            allowedToolIds = setOf("browser.research"),
            expiresAtMillis = System.currentTimeMillis() + 60_000L
        ),
        taskId = "task-1",
        idempotencyKey = key,
        actionFingerprint = "fingerprint-1",
        nowMillis = System.currentTimeMillis()
    )
}
