package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assume.assumeTrue
import org.junit.Test
import org.junit.runner.RunWith

/**
 * Physical-device lifecycle regression. Skips unless the pinned model is
 * already installed; never downloads a model or changes device settings.
 */
@RunWith(AndroidJUnit4::class)
class LiteRtCancellationStabilityTest {
    @Test
    fun cancelledNativeTurnStopsBeforeConversationAndEngineClose() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        assumeTrue(
            "Install the verified local model before running native cancellation qualification.",
            JarvisLocalModelManager.isInstalled(context)
        )

        val provider = LiteRtLocalAiProvider(context)
        try {
            // Warm the engine first so the cancellation below targets an active
            // native conversation rather than cold model initialization.
            val warmAnswer = provider.generate("Reply with exactly: JARVIS-WARM-OK")
            check(warmAnswer.isNotBlank())

            val longPrompt = "Write a detailed technical explanation of Android concurrency, " +
                "resource ownership, model inference and cancellation. ".repeat(20)
            val request = async(Dispatchers.Default, start = CoroutineStart.UNDISPATCHED) {
                provider.generate(longPrompt)
            }
            withTimeout(15_000) {
                while (!provider.isNativeInferenceActiveForDiagnostics() ||
                    !provider.hasNativeInferenceProducedContentForDiagnostics()) {
                    check(request.isActive) {
                        "The inference request completed before native streaming became active."
                    }
                    delay(10)
                }
            }
            // Verify the native stream remains live immediately before cancelling.
            check(provider.isNativeInferenceActiveForDiagnostics()) {
                "Native streaming completed before the cancellation probe."
            }
            check(provider.hasNativeInferenceProducedContentForDiagnostics()) {
                "The model did not emit content before the cancellation probe."
            }
            request.cancelAndJoin()
            check(request.isCancelled) { "The request was not cancelled while native streaming was active." }

            // shutdown() must wait for LiteRT-LM's terminal callback before it
            // closes the Conversation and then the Engine.
            withTimeout(35_000) {
                provider.shutdown()
            }
            check(!provider.isNativeInferenceActiveForDiagnostics()) {
                "Native inference still reports active after shutdown completed."
            }
        } finally {
            withTimeout(35_000) {
                provider.shutdown()
            }
        }
    }
}
