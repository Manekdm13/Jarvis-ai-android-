package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OfflineTtsVoicePolicyTest {
    @Test
    fun selectsEnglishByDefaultAndUrduForUrduScript() {
        assertEquals("en", OfflineTtsVoicePolicy.preferredLanguage("Hello, how can I help?"))
        assertEquals("ur", OfflineTtsVoicePolicy.preferredLanguage("آپ کی مدد کیسے کر سکتا ہوں؟"))
    }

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
