package com.manekdm13.jarvis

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
    fun replacementLeaseAcquiredBeforeShutdownCommitCancelsThePendingClose() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivityLease = registry.acquire()
        val shutdownPermit = checkNotNull(oldActivityLease.beginShutdown())

        // A replacement can be created while the old Activity waits for the
        // process operation lock. The final-close decision must see this lease.
        val replacementLease = registry.acquire()
        assertEquals(true, registry.hasActiveProviders)
        assertEquals(false, shutdownPermit.commit())
        shutdownPermit.finish()

        assertEquals(false, registry.isShutdownInProgress)
        assertEquals(true, replacementLease.release())
    }

    @Test
    fun leaseAcquiredAfterShutdownCommitIsSerializedAsTheNextRuntimeGeneration() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivityLease = registry.acquire()
        val shutdownPermit = checkNotNull(oldActivityLease.beginShutdown())

        // Once commit wins under the registry lock, a subsequent Activity is
        // a new generation. Its operations must wait on the shared operation lock.
        assertEquals(true, shutdownPermit.commit())
        val replacementLease = registry.acquire()
        assertEquals(true, registry.isShutdownInProgress)
        assertEquals(true, registry.hasActiveProviders)

        shutdownPermit.finish()
        assertEquals(false, registry.isShutdownInProgress)
        assertEquals(true, replacementLease.release())
    }

    @Test
    fun providerCreatedAfterShutdownCommitCannotEnterUntilNativeCleanupFinishes() = runBlocking {
        val registry = LiteRtLmProviderLeaseRegistry()
        val originalLease = registry.acquire()
        val shutdownPermit = checkNotNull(originalLease.beginShutdown())
        val operationLock = LiteRtLmProcessRuntime.operationLock
        val cleanupMayFinish = kotlinx.coroutines.CompletableDeferred<Unit>()
        val cleanupStarted = kotlinx.coroutines.CompletableDeferred<Unit>()
        val replacementOperationEntered = kotlinx.coroutines.CompletableDeferred<Unit>()

        val cleanup = async(Dispatchers.Default) {
            operationLock.withLock {
                assertEquals(true, shutdownPermit.commit())
                cleanupStarted.complete(Unit)
                cleanupMayFinish.await()
                shutdownPermit.finish()
            }
        }
        cleanupStarted.await()

        val replacementLease = registry.acquire()
        val replacementOperation = async(
            start = kotlinx.coroutines.CoroutineStart.UNDISPATCHED
        ) {
            // UNDISPATCHED runs through the attempted mutex acquisition before
            // returning, so the following assertion cannot pass merely because
            // a background dispatcher has not scheduled this coroutine yet.
            operationLock.withLock {
                replacementOperationEntered.complete(Unit)
            }
        }

        assertEquals(
            "A new provider must not enter native operations while the previous generation is closing.",
            false,
            replacementOperationEntered.isCompleted
        )
        cleanupMayFinish.complete(Unit)
        cleanup.await()
        replacementOperation.await()
        assertEquals(true, replacementOperationEntered.isCompleted)
        assertEquals(true, replacementLease.release())
    }

    @Test
    fun cancelledBeforeCommitShutdownPermitDoesNotStrandTheRegistry() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val lease = registry.acquire()
        val shutdownPermit = checkNotNull(lease.beginShutdown())

        shutdownPermit.finish()
        val nextLease = registry.acquire()
        val nextPermit = checkNotNull(nextLease.beginShutdown())
        assertEquals(true, nextPermit.commit())
        nextPermit.finish()
    }

    @Test
    fun nativeEngineCloseFailureDetachesReferenceAndMarksRuntimeUnusable() {
        var engineReference: Any? = Any()
        var runtimePoisoned = false
        var observedFailure: Throwable? = null
        val expectedFailure = IllegalStateException("native close failed")
        var thrownFailure: Throwable? = null

        try {
            LiteRtNativeResourceClosePolicy.detachBeforeClose(
                resource = engineReference,
                detach = { engineReference = null },
                close = {
                    // The stale reference must already be detached before native close.
                    assertEquals(null, engineReference)
                    throw expectedFailure
                },
                onFailure = { failure ->
                    runtimePoisoned = true
                    observedFailure = failure
                }
            )
        } catch (failure: Throwable) {
            thrownFailure = failure
        }

        assertEquals(null, engineReference)
        assertEquals(true, runtimePoisoned)
        assertEquals(expectedFailure, observedFailure)
        assertEquals(expectedFailure, thrownFailure)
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
