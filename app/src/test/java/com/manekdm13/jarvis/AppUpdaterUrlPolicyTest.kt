package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterUrlPolicyTest {
    @Test
    fun acceptsOnlyOfficialVersionBoundReleaseAssetUrls() {
        assertTrue(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS-Android.apk",
                "0.3.3"
            )
        )
    }

    @Test
    fun rejectsWrongRepositoryHostPortQueryFragmentAndEncodedPaths() {
        val invalid = listOf(
            "https://github.com/other/repo/releases/download/v0.3.3/JARVIS.apk",
            "https://user@github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS.apk",
            "https://github.com:8443/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS.apk",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS.apk?download=1",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS.apk#fragment",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/%2e%2e%2fJARVIS.apk",
            "http://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/JARVIS.apk"
        )
        invalid.forEach { value ->
            assertFalse("Unexpected release asset URL accepted: $value", AppUpdater.isTrustedReleaseAssetUrl(value))
        }
    }

    @Test
    fun rejectsAssetWhenReleaseTagDoesNotMatchTheMetadataVersion() {
        assertFalse(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/JARVIS.apk",
                "0.3.3"
            )
        )
    }

    @Test
    fun acceptsOnlyStructuredNumericVersionNames() {
        assertTrue(AppUpdater.isSafeVersionName("0.3.3"))
        assertTrue(AppUpdater.isSafeVersionName("1.2.3-rc.1"))
        assertFalse(AppUpdater.isSafeVersionName("../0.3.3"))
        assertFalse(AppUpdater.isSafeVersionName("latest"))
        assertFalse(AppUpdater.isSafeVersionName("999999999999999999999.1"))
    }
}
