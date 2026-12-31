package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OfflineTtsVoicePolicyTest {
    @Test
    fun permitsOnlyLocallyInstalledEnglishAndUrduVoices() {
        assertTrue(OfflineTtsVoicePolicy.isAllowed(false, "en"))
        assertTrue(OfflineTtsVoicePolicy.isAllowed(false, "ur"))
        assertFalse(OfflineTtsVoicePolicy.isAllowed(true, "en"))
        assertFalse(OfflineTtsVoicePolicy.isAllowed(true, "ur"))
        assertFalse(OfflineTtsVoicePolicy.isAllowed(false, "fr"))
        assertFalse(OfflineTtsVoicePolicy.isAllowed(false, null))
    }
}
