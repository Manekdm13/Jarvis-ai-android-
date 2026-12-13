package com.manekdm13.jarvis

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AiRouterTest {
    @Test fun autoUsesOnlineWhenAvailable() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("cloud answer", response.text); assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls); assertEquals(0, local.calls)
    }

    @Test fun autoFallsBackToReadyLocalModelWhenOnlineFails() = runBlocking {
        val online = FakeOnline(failure = IllegalStateException("network down")); val local = FakeLocal("offline answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("offline answer", response.text); assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(1, local.calls)
    }

    @Test fun autoFallbackPreservesTheCompleteConversationPrompt() = runBlocking {
        val conversationPrompt = """
            SYSTEM: You are JARVIS.
            USER PROFILE: prefers concise explanations.
            CONVERSATION HISTORY:
            User: My project is about food safety.
            Assistant: We discussed HACCP.
            CURRENT USER MESSAGE: Explain the next step.
        """.trimIndent()
        val online = FakeOnline(failure = IllegalStateException("network down"))
        val local = FakeLocal("offline answer")

        val response = AiRouter(online, local).generate(conversationPrompt, AiMode.AUTO)

        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(conversationPrompt, local.lastPrompt)
        assertTrue(local.lastPrompt.orEmpty().contains("We discussed HACCP."))
        assertTrue(local.lastPrompt.orEmpty().contains("CURRENT USER MESSAGE: Explain the next step."))
    }

    @Test fun offlineOnlyNeverCallsOnlineProvider() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY)
        assertEquals(AiResponseSource.LOCAL, response.source); assertEquals(0, online.calls); assertEquals(1, local.calls)
    }

    @Test fun autoDoesNotFallbackWhenModelIsNotReady() = runBlocking {
        val online = FakeOnline(failure = IllegalStateException("network down")); val local = FakeLocal("unused", LocalModelStatus.NOT_DOWNLOADED)
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is IllegalStateException); assertEquals("network down", error?.message); assertEquals(0, local.calls)
    }

    @Test fun offlineOnlyFailsClearlyWhenModelIsUnavailable() = runBlocking {
        val online = FakeOnline("should not be used"); val local = FakeLocal("unused", LocalModelStatus.DOWNLOADING)
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY) }.exceptionOrNull()
        assertTrue(error is IllegalStateException); assertTrue(error?.message.orEmpty().contains("not ready"))
        assertEquals(0, online.calls); assertEquals(0, local.calls)
    }

    @Test fun cancellationIsNotConvertedIntoOfflineFallback() = runBlocking {
        val online = FakeOnline(failure = kotlinx.coroutines.CancellationException("cancel")); val local = FakeLocal("should not run")
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is kotlinx.coroutines.CancellationException); assertEquals(0, local.calls)
    }

    @Test fun blankPromptIsRejectedBeforeCallingProviders() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val error = runCatching { AiRouter(online, local).generate(" ", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is IllegalArgumentException); assertEquals(0, online.calls); assertEquals(0, local.calls)
    }

    @Test fun emptyOnlineResponseFallsBackToReadyLocal() = runBlocking {
        val online = FakeOnline(" "); val local = FakeLocal("offline answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("offline answer", response.text); assertEquals(AiResponseSource.LOCAL, response.source)
    }

    private class FakeOnline(private val response: String = "", private val failure: Exception? = null) : OnlineAiProvider {
        var calls = 0
        override suspend fun generate(prompt: String): String { calls++; failure?.let { throw it }; return response }
    }
    private class FakeLocal(private val response: String, override val status: LocalModelStatus = LocalModelStatus.READY) : LocalAiProvider {
        var calls = 0
        var lastPrompt: String? = null
        override suspend fun generate(prompt: String): String { calls++; lastPrompt = prompt; return response }
    }
}
