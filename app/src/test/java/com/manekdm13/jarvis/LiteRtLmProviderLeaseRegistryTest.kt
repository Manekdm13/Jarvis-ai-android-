package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

class LiteRtLmProviderLeaseRegistryTest {
    @Test
    fun oldActivityCannotCloseRuntimeWhileReplacementOwnsALease() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivity = registry.acquire()
        val replacement = registry.acquire()

        assertNull(oldActivity.beginShutdown())
        assertFalse(oldActivity.release())
        val finalPermit = replacement.beginShutdown()
        assertNotNull(finalPermit)
        assertTrue(finalPermit!!.commit())
        finalPermit.finish()
        assertFalse(finalPermit.commit())
    }

    @Test
    fun replacementAcquiredBeforeShutdownCommitCancelsFinalClose() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivity = registry.acquire()
        val permit = assertNotNullAndReturn(oldActivity.beginShutdown())
        val replacement = registry.acquire()

        assertFalse(permit.commit())
        permit.finish()
        val nextPermit = replacement.beginShutdown()
        assertNotNull(nextPermit)
        assertTrue(nextPermit!!.commit())
        nextPermit.finish()
    }

    @Test
    fun shutdownCommitBlocksNewProviderUntilNativeEngineCloseFinishes() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivity = registry.acquire()
        val permit = assertNotNullAndReturn(oldActivity.beginShutdown())

        assertTrue(permit.commit())
        val acquired = CountDownLatch(1)
        val replacementRef = AtomicReference<LiteRtLmProviderLeaseRegistry.Lease?>()
        val acquisitionThread = Thread {
            replacementRef.set(registry.acquire())
            acquired.countDown()
        }
        acquisitionThread.start()

        assertFalse(
            "A new provider must not acquire the engine while shutdown is in progress.",
            acquired.await(100, TimeUnit.MILLISECONDS)
        )
        permit.finish()
        assertTrue(
            "Provider acquisition should resume after native cleanup is complete.",
            acquired.await(2, TimeUnit.SECONDS)
        )
        acquisitionThread.join(2_000)
        val replacement = replacementRef.get()
        assertNotNull(replacement)
        val nextPermit = replacement!!.beginShutdown()
        assertNotNull(nextPermit)
        assertTrue(nextPermit!!.commit())
        nextPermit.finish()
    }

    @Test
    fun repeatedLeaseReleaseIsIdempotent() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val lease = registry.acquire()
        assertTrue(lease.release())
        assertFalse(lease.release())
        assertTrue(lease.isReleased)
    }

    private fun assertNotNullAndReturn(
        permit: LiteRtLmProviderLeaseRegistry.ShutdownPermit?
    ): LiteRtLmProviderLeaseRegistry.ShutdownPermit {
        assertNotNull(permit)
        return permit!!
    }
}
