package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class LocalModelSamplingPolicyTest {
    @Test fun usesQwenRecommendedThinkingModeSampling() {
        val sampler = LocalModelSamplingPolicy.samplerConfig
        assertEquals(20, sampler.topK)
        assertEquals(0.95, sampler.topP!!, 0.000001)
        assertEquals(0.6, sampler.temperature!!, 0.000001)
    }
}
