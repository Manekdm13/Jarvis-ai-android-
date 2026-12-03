package com.manekdm13.jarvis

import java.io.File
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.flowOf
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalInferenceContractTest {
    @Test fun artifactRequiresHttpsAndPinnedSha256() {
        val digest = "a".repeat(64)
        val insecure = runCatching {
            LocalModelArtifact("http://models.example/model.gguf", "model.gguf", digest, 2_000_000)
        }.exceptionOrNull()
        val unpinned = runCatching {
            LocalModelArtifact("https://models.example/model.gguf", "model.gguf", "unknown", 2_000_000)
        }.exceptionOrNull()
        assertTrue(insecure is IllegalArgumentException)
        assertTrue(unpinned is IllegalArgumentException)
    }

    @Test fun artifactRejectsUnsafeFilenamesAndImpossibleSizes() {
        val digest = "b".repeat(64)
        assertTrue(runCatching {
            LocalModelArtifact("https://models.example/model.gguf", "../model.gguf", digest, 2_000_000)
        }.isFailure)
        assertTrue(runCatching {
            LocalModelArtifact("https://models.example/model.gguf", "model.gguf", digest, 2_000_000, 3_000_000)
        }.isFailure)
    }

    @Test fun runtimeProviderCollectsTokensAndReportsEngineState() = runBlocking {
        val engine = FakeLocalEngine()
        val provider = RuntimeLocalAiProvider(engine)
        assertEquals(LocalModelStatus.READY, provider.status)
        assertEquals("offline answer", provider.generate("hello"))
    }

    @Test fun runtimeProviderRejectsCallsBeforeModelIsReady() = runBlocking {
        val engine = FakeLocalEngine(LocalModelStatus.NOT_DOWNLOADED)
        val error = runCatching { RuntimeLocalAiProvider(engine).generate("hello") }.exceptionOrNull()
        assertTrue(error is IllegalStateException)
        assertEquals(0, engine.generationCalls)
    }

    private class FakeLocalEngine(initial: LocalModelStatus = LocalModelStatus.READY) : LocalInferenceEngine {
        override val status = MutableStateFlow(initial)
        var generationCalls = 0
        override suspend fun load(modelFile: File) { status.value = LocalModelStatus.READY }
        override fun generate(prompt: String) = flowOf("offline ", "answer").also { generationCalls++ }
        override suspend fun unload() { status.value = LocalModelStatus.NOT_DOWNLOADED }
    }
}
