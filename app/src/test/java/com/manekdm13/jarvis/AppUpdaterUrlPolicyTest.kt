package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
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
        assertFalse(AppUpdater.isSafeVersionName("999999999999999999999.1.0"))
        assertFalse(AppUpdater.isSafeVersionName("01.2.3"))
        assertFalse(AppUpdater.isSafeVersionName("1.2"))
        assertFalse(AppUpdater.isSafeVersionName("1.2.3.4"))
        assertFalse(AppUpdater.isSafeVersionName("1.2.3-01"))
    }

    @Test
    fun releaseDigestMustBeAFullSha256HexDigest() {
        assertTrue(AppUpdater.isSafeReleaseDigest("sha256:" + "a".repeat(64)))
        assertTrue(AppUpdater.isSafeReleaseDigest("sha256:" + "A1".repeat(32)))
        assertFalse(AppUpdater.isSafeReleaseDigest("sha1:" + "a".repeat(64)))
        assertFalse(AppUpdater.isSafeReleaseDigest("sha256:" + "a".repeat(63)))
        assertFalse(AppUpdater.isSafeReleaseDigest("sha256:" + "g".repeat(64)))
        assertFalse(AppUpdater.isSafeReleaseDigest("sha256:" + "a".repeat(65)))
    }

    @Test
    fun releaseVersionComparisonHandlesNumericComponentsAndPrereleases() {
        assertTrue(AppUpdater.compareVersions("0.3.10", "0.3.9") > 0)
        assertTrue(AppUpdater.compareVersions("1.0.0", "1.0.0-rc.1") > 0)
        assertTrue(AppUpdater.compareVersions("1.0.0-rc.2", "1.0.0-rc.10") < 0)
        assertTrue(AppUpdater.compareVersions("1.0.0-alpha", "1.0.0-beta") < 0)
        assertTrue(
            AppUpdater.compareVersions(
                "1.0.0-rc.999999999999999999999",
                "1.0.0-rc.99999999999999999999"
            ) > 0
        )
        assertEquals(0, AppUpdater.compareVersions("1.2.3+build.1", "1.2.3+build.2"))
    }
}
