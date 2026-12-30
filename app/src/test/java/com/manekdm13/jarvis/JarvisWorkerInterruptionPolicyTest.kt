package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class JarvisWorkerInterruptionPolicyTest {
    @Test
    fun offlineModeTakesPrecedenceOverGenericWorkerStop() {
        assertEquals(
            JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE,
            JarvisWorkerInterruptionPolicy.resolve(isStopped = true, offlineOnly = true)
        )
    }

    @Test
    fun onlineWorkerStopReleasesOnlyItsLeaseAndPreservesTaskApproval() {
        assertEquals(
            JarvisWorkerInterruptionDisposition.RELEASE_LEASE,
            JarvisWorkerInterruptionPolicy.resolve(isStopped = true, offlineOnly = false)
        )
    }

    @Test
    fun activeOnlineWorkerUsesNormalFailureAndRetryPolicy() {
        assertEquals(
            JarvisWorkerInterruptionDisposition.ACTIVE,
            JarvisWorkerInterruptionPolicy.resolve(isStopped = false, offlineOnly = false)
        )
    }

    @Test
    fun offlineBoundaryStillPausesEvenIfWorkManagerHasNotMarkedWorkerStoppedYet() {
        assertEquals(
            JarvisWorkerInterruptionDisposition.PAUSE_FOR_OFFLINE,
            JarvisWorkerInterruptionPolicy.resolve(isStopped = false, offlineOnly = true)
        )
    }
}
