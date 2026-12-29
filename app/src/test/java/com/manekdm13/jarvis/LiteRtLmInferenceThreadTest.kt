package com.manekdm13.jarvis

import com.google.ai.edge.litertlm.Contents
import com.google.ai.edge.litertlm.Message
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.awaitAll
import kotlinx.coroutines.delay
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import kotlinx.coroutines.sync.withLock
import org.junit.Assert.assertEquals
import org.junit.Test
import java.util.Collections
import java.util.concurrent.atomic.AtomicInteger

class LiteRtLmInferenceThreadTest {
    @Test
    fun visibleReplyContentsNeverIncludeThePrivateThinkingChannel() {
        val message = Message.model(
            contents = Contents.of("The user-visible answer."),
            channels = mapOf("thought" to "Private internal reasoning must stay hidden.")
        )

        assertEquals("The user-visible answer.", message.contents.toString())
        assertEquals("Private internal reasoning must stay hidden.", message.channels["thought"])
        assertEquals(
            "Stringifying only visible contents must not expose a reasoning channel.",
            "The user-visible answer.",
            message.contents.toString()
        )
    }

    @Test
    fun recreatedActivityLeaseCannotShutDownTheSharedRuntime() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivityLease = registry.acquire()
        val newActivityLease = registry.acquire()

        // Disposing the old Activity must not close an engine still owned by
        // the replacement Activity. Releasing one lease twice is harmless.
        assertEquals(false, oldActivityLease.release())
        assertEquals(false, oldActivityLease.release())
        assertEquals(true, newActivityLease.release())
        assertEquals(false, newActivityLease.release())

        // The same process runtime can be leased again after final cleanup.
        assertEquals(true, registry.acquire().release())
    }

    @Test
    fun replacementLeaseAcquiredBeforeFinalCleanupCheckKeepsRuntimeAlive() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivityLease = registry.acquire()

        // The old Activity releases its lease, then waits for operationLock.
        assertEquals(true, oldActivityLease.release())
        assertEquals(false, registry.hasActiveProviders)

        // A replacement Activity may be created before old cleanup gets the lock.
        val replacementLease = registry.acquire()
        assertEquals(true, registry.hasActiveProviders)

        // The old Activity's in-lock hasActiveProviders recheck must now skip close.
        assertEquals(true, replacementLease.release())
        assertEquals(false, registry.hasActiveProviders)
    }

    @Test
    fun nativeOperationsStayOnOneThreadAndNeverOverlap() = runBlocking {
        val active = AtomicInteger(0)
        val maximumActive = AtomicInteger(0)
        val threadIds = Collections.synchronizedSet(mutableSetOf<Long>())

        val operations = (0 until 12).map {
            async(Dispatchers.Default) {
                withContext(LiteRtLmInferenceThread.dispatcher) {
                    val threadBefore = Thread.currentThread().id
                    threadIds += threadBefore
                    val nowActive = active.incrementAndGet()
                    maximumActive.updateAndGet { previous -> maxOf(previous, nowActive) }
                    try {
                        Thread.sleep(5)
                        assertEquals(threadBefore, Thread.currentThread().id)
                    } finally {
                        active.decrementAndGet()
                    }
                }
            }
        }
        operations.awaitAll()

        assertEquals("Native calls must be confined to one OS thread.", 1, threadIds.size)
        assertEquals("Native calls must never overlap.", 1, maximumActive.get())
    }

    @Test
    fun independentlyCreatedProvidersShareOneProcessWideNativeOwnershipLock() = runBlocking {
        val activityProviderLock = LiteRtLmProcessRuntime.operationLock
        val recreatedActivityProviderLock = LiteRtLmProcessRuntime.operationLock
        val active = AtomicInteger(0)
        val maximumActive = AtomicInteger(0)

        val operations = (0 until 24).map { index ->
            async(Dispatchers.Default) {
                val providerLock = if (index % 2 == 0) activityProviderLock else recreatedActivityProviderLock
                providerLock.withLock {
                    val nowActive = active.incrementAndGet()
                    maximumActive.updateAndGet { previous -> maxOf(previous, nowActive) }
                    try {
                        delay(5)
                    } finally {
                        active.decrementAndGet()
                    }
                }
            }
        }
        operations.awaitAll()
        assertEquals("Different Activity/provider instances must not overlap native ownership.", 1, maximumActive.get())
    }
}
