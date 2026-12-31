package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class LocalModelResourcePolicyTest {
    @Test fun refusesModelInitializationUnderMemoryPressure() {
        assertFalse(LocalModelResourcePolicy.canInitialize(2_749_999_999L, false))
        assertFalse(LocalModelResourcePolicy.canInitialize(4_000_000_000L, true))
    }

    @Test fun permitsInitializationOnlyAboveTheConfiguredSafetyFloor() {
        assertTrue(LocalModelResourcePolicy.canInitialize(2_750_000_000L, false))
        assertTrue(LocalModelResourcePolicy.canInitialize(3_500_000_000L, false))
    }
}
