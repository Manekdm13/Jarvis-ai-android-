package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class VoiceRecognitionPolicyTest {
    @Test fun offlineOnlyRequiresAnOnDeviceRecognizer() {
        assertTrue(VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("OFFLINE_ONLY", 35, true))
        assertTrue(runCatching {
            VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("OFFLINE_ONLY", 30, true)
        }.exceptionOrNull() is IllegalStateException)
        assertTrue(runCatching {
            VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("OFFLINE_ONLY", 35, false)
        }.exceptionOrNull() is IllegalStateException)
    }

    @Test fun unknownModeFailsClosedToOnDeviceRecognition() {
        assertTrue(VoiceRecognitionPolicy.mustUseOnDeviceRecognizer("UNKNOWN"))
        assertTrue(runCatching {
            VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("UNKNOWN", 35, false)
        }.exceptionOrNull() is IllegalStateException)
    }

    @Test fun onlineModesPreferOnDeviceButMayUseSystemRecognizer() {
        assertTrue(VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("AUTO", 35, true))
        assertFalse(VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("AUTO", 35, false))
        assertFalse(VoiceRecognitionPolicy.shouldUseOnDeviceRecognizer("ONLINE_ONLY", 30, true))
    }
}
