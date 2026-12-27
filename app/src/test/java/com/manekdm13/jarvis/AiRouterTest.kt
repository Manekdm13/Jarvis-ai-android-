package com.manekdm13.jarvis

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class AiRouterTest {
    @Test
    fun autoUsesOnlineForBestQualityWhenConnectedEvenIfLocalIsReady() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("cloud answer", response.text)
        assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun autoUsesOnlineWhenLocalModelIsNotReady() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("unused", LocalModelStatus.NOT_DOWNLOADED)
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun autoFallsBackToInstalledModelAwaitingFirstUseIntegrityVerification() = runBlocking {
        val online = FakeOnline(failure = IllegalStateException("network down"))
        val local = FakeLocal("verified local answer", LocalModelStatus.VERIFICATION_REQUIRED)
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("verified local answer", response.text)
        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(1, online.calls)
        // The concrete LiteRT provider hashes the installed artifact before inference.
        assertEquals(1, local.calls)
    }

    @Test
    fun autoFallsBackToReadyLocalModelWhenGatewayFails() = runBlocking {
        val online = FakeOnline(failure = IllegalStateException("network down"))
        val local = FakeLocal("offline answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("offline answer", response.text)
        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(1, online.calls)
        assertEquals(1, local.calls)
    }

    @Test
    fun autoDoesNotFallBackToLocalWhenOnlineSucceeds() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("unused", failure = IllegalStateException("must not be called"))
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals("cloud answer", response.text)
        assertEquals(1, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun autoReportsLocalFailureWhenGatewayAndLocalBothFail() = runBlocking {
        val online = FakeOnline(failure = IllegalStateException("gateway failed"))
        val local = FakeLocal("unused", failure = IllegalStateException("local model failed"))
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is IllegalStateException)
        assertEquals("local model failed", error?.message)
        assertEquals(1, online.calls)
        assertEquals(1, local.calls)
    }

    @Test
    fun offlineOnlyNeverCallsOnlineProvider() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY)
        assertEquals("local answer", response.text)
        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(0, online.calls)
        assertEquals(1, local.calls)
    }

    @Test
    fun offlineOnlyFailsClearlyWhenModelIsUnavailable() = runBlocking {
        val online = FakeOnline("should not be used")
        val local = FakeLocal("unused", LocalModelStatus.DOWNLOADING)
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY) }.exceptionOrNull()
        assertTrue(error is IllegalStateException)
        assertTrue(error?.message.orEmpty().contains("not ready"))
        assertEquals(0, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun offlineOnlyAllowsProviderToVerifyPreviouslyInstalledModelBeforeFirstTurn() = runBlocking {
        val online = FakeOnline("must not run")
        val local = FakeLocal("verified local answer", LocalModelStatus.VERIFICATION_REQUIRED)
        val response = AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY)
        assertEquals("verified local answer", response.text)
        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals(0, online.calls)
        assertEquals(1, local.calls)
    }

    @Test
    fun onlineOnlyNeverCallsLocalProvider() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("local answer")
        val response = AiRouter(online, local).generate("hello", AiMode.ONLINE_ONLY)
        assertEquals(AiResponseSource.ONLINE, response.source)
        assertEquals(1, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun onlineCancellationIsNeverConvertedIntoOfflineFallback() = runBlocking {
        val online = FakeOnline(failure = CancellationException("cancel"))
        val local = FakeLocal("should not run")
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is CancellationException)
        assertEquals(1, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun offlineCancellationPropagatesWithoutAnOnlineRequest() = runBlocking {
        val online = FakeOnline("must not run")
        val local = FakeLocal("unused", failure = CancellationException("cancel"))
        val error = runCatching { AiRouter(online, local).generate("hello", AiMode.OFFLINE_ONLY) }.exceptionOrNull()
        assertTrue(error is CancellationException)
        assertEquals(0, online.calls)
        assertEquals(1, local.calls)
    }

    @Test
    fun blankPromptIsRejectedBeforeCallingProviders() = runBlocking {
        val online = FakeOnline("cloud answer")
        val local = FakeLocal("local answer")
        val error = runCatching { AiRouter(online, local).generate(" ", AiMode.AUTO) }.exceptionOrNull()
        assertTrue(error is IllegalArgumentException)
        assertEquals(0, online.calls)
        assertEquals(0, local.calls)
    }

    @Test
    fun emptyOnlineResponseFallsBackToReadyLocalModel() = runBlocking {
        val online = FakeOnline(" ")
        val local = FakeLocal("offline answer")
        val response = AiRouter(online, local).generate("hello", AiMode.AUTO)
        assertEquals(AiResponseSource.LOCAL, response.source)
        assertEquals("offline answer", response.text)
        assertEquals(1, online.calls)
        assertEquals(1, local.calls)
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
