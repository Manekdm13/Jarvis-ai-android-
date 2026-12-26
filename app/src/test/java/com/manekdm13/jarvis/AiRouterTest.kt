package com.manekdm13.jarvis

import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AiRouterTest {
    @Test fun autoUsesLocalWhenReadyAndDoesNotCallOnline() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("local answer", response.text); assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(0, online.calls); assertEquals(1, local.calls)
    }

    @Test fun autoFallsBackToOnlineWhenLocalModelIsNotReady() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("unused", LocalModelStatus.NOT_DOWNLOADED)
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("cloud answer", response.text); assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls); assertEquals(0, local.calls)
    }

    @Test fun autoFallsBackToOnlineWhenLocalInferenceFails() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("unused", failure = IllegalStateException("corrupt local model"))
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("cloud answer", response.text); assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls); assertEquals(1, local.calls)
    }

    @Test fun offlineOnlyNeverCallsOnlineProvider() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY)
        assertEquals(AiResponseSource.LOCAL, response.source); assertEquals(0, online.calls); assertEquals(1, local.calls)
    }

    @Test fun offlineOnlyFailsClearlyWhenModelIsUnavailable() = runBlocking {
        val online = FakeOnline("should not be used"); val local = FakeLocal("unused", LocalModelStatus.DOWNLOADING)
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY) }.exceptionOrNull()
        assertTrue(error is IllegalStateException); assertTrue(error?.message.orEmpty().contains("not ready"))
        assertEquals(0, online.calls); assertEquals(0, local.calls)
    }

    @Test fun localInferenceCancellationIsNotConvertedIntoOnlineFallback() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("unused", failure = kotlinx.coroutines.CancellationException("cancel"))
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is kotlinx.coroutines.CancellationException); assertEquals(0, online.calls); assertEquals(1, local.calls)
    }

    @Test fun blankPromptIsRejectedBeforeCallingProviders() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal("local answer")
        val error = runCatching { AiRouter(online, local).generate(" ", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is IllegalArgumentException); assertEquals(0, online.calls); assertEquals(0, local.calls)
    }

    @Test fun emptyLocalResponseFallsBackToOnline() = runBlocking {
        val online = FakeOnline("cloud answer"); val local = FakeLocal(" ")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals(AiResponseSource.ONLINE, response.source); assertEquals("cloud answer", response.text)
        assertEquals(1, online.calls)
    }

    private class FakeOnline(
        private val response: String = "",
        private val failure: Exception? = null
    ) : OnlineAiProvider {
        var calls = 0
        override suspend fun generate(prompt: String): String {
            calls++
            failure?.let { throw it }
            return response
        }
    }

    private class FakeLocal(
        private val response: String,
        override val status: LocalModelStatus = LocalModelStatus.READY,
        private val failure: Exception? = null
    ) : LocalAiProvider {
        var calls = 0
        override suspend fun generate(prompt: String): String {
            calls++
            failure?.let { throw it }
            return response
        }
    }
}
