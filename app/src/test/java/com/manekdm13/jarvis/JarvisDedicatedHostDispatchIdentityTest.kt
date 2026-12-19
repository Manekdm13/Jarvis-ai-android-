package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class JarvisDedicatedHostDispatchIdentityTest {
    @Test
    fun retriesOfSameAttemptAreIdempotent() {
        val first = JarvisDedicatedHostDispatchIdentity.dispatchId("host-a", "mission-1", "attempt-001")
        val retry = JarvisDedicatedHostDispatchIdentity.dispatchId("host-a", "mission-1", "attempt-001")
        assertEquals(first, retry)
        assertEquals(
            JarvisDedicatedHostDispatchIdentity.taskId("host-a", first),
            JarvisDedicatedHostDispatchIdentity.taskId("host-a", retry)
        )
    }

    @Test
    fun separatelyApprovedAttemptsGetDistinctDispatchIdentities() {
        val first = JarvisDedicatedHostDispatchIdentity.dispatchId("host-a", "mission-1", "attempt-001")
        val second = JarvisDedicatedHostDispatchIdentity.dispatchId("host-a", "mission-1", "attempt-002")
        assertNotEquals(first, second)
    }
}
