package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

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
    fun shutdownCommitSerializesNewGenerationUntilOldCloseFinishes() {
        val registry = LiteRtLmProviderLeaseRegistry()
        val oldActivity = registry.acquire()
        val permit = assertNotNullAndReturn(oldActivity.beginShutdown())

        assertTrue(permit.commit())
        val replacement = registry.acquire()
        assertFalse(permit.commit())
        permit.finish()

        val nextPermit = replacement.beginShutdown()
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
