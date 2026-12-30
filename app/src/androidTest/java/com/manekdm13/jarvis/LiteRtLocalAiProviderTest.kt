package com.manekdm13.jarvis

import android.content.Context
import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Message
import android.content.ContextWrapper
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.File

@RunWith(AndroidJUnit4::class)
class LiteRtLocalAiProviderTest {
    @Test
    fun modelMessageContentsExposeOnlyUserVisibleTextAndKeepThoughtChannelSeparate() {
        val message = Message.model(
            contents = Contents.of("The user-visible answer."),
            channels = mapOf("thought" to "Private internal reasoning must stay hidden.")
        )

        assertEquals("The user-visible answer.", message.contents.toString())
        assertEquals("Private internal reasoning must stay hidden.", message.channels["thought"])
        assertEquals("The user-visible answer.", message.toString())
    }

    private class IsolatedAppContext(
        base: Context,
        private val isolatedFilesDir: File
    ) : ContextWrapper(base) {
        override fun getApplicationContext(): Context = this
        override fun getFilesDir(): File = isolatedFilesDir
    }

    @Test
    fun offlineProviderReportsMissingModelWithoutStartingRuntimeOrNetwork() = runBlocking {
        val base = InstrumentationRegistry.getInstrumentation().targetContext
        val isolatedFilesDir = File(base.cacheDir, "local-ai-provider-test-${System.nanoTime()}")
        assertTrue(isolatedFilesDir.mkdirs())
        val context = IsolatedAppContext(base, isolatedFilesDir)
        val provider = LiteRtLocalAiProvider(context)
        try {
            // Releasing resident model resources must not release the Activity's
            // provider lease; later Offline-only turns must be able to reload it.
            provider.unloadEngine()
            assertFalse(provider.isModelInstalled())
            assertEquals(LocalModelStatus.NOT_DOWNLOADED, provider.status)

            val failure = runCatching { provider.generate("Hello, JARVIS.") }.exceptionOrNull()
            assertTrue(failure?.message.orEmpty(), failure is IllegalStateException)
            assertTrue(failure?.message.orEmpty().contains("not installed"))
            assertEquals(LocalModelStatus.FAILED, provider.status)

            provider.shutdown()
            // A late completion callback from the disposed Activity must be harmless.
            provider.unloadEngine()
            val afterShutdown = runCatching { provider.generate("This provider is disposed.") }.exceptionOrNull()
            assertTrue(afterShutdown?.message.orEmpty().contains("lifecycle has already been shut down"))
        } finally {
            provider.shutdown()
            isolatedFilesDir.deleteRecursively()
        }
    }

    @Test
    fun modelCatalogHasBoundedPinnedArtifactMetadata() {
        assertEquals("Qwen3 1.7B (INT8)", JarvisLocalModelManager.MODEL_DISPLAY_NAME)
        assertEquals("1.63 GiB", JarvisLocalModelManager.MODEL_SIZE_LABEL)
        assertEquals(1_754_890_240L, JarvisLocalModelManager.EXPECTED_BYTES)
    }
}
