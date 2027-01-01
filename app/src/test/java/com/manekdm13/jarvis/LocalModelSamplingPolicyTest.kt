package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class LocalModelSamplingPolicyTest {
    @Test fun usesQwenRecommendedThinkingModeSampling() {
        assertEquals(20, LocalModelSamplingPolicy.topK)
        assertEquals(0.95, LocalModelSamplingPolicy.topP, 0.000001)
        assertEquals(0.6, LocalModelSamplingPolicy.temperature, 0.000001)
    }
}
