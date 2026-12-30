package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class AppUpdateSecurityTest {
    @Test fun acceptsOnlyVersionTriples() {
        assertTrue(AppUpdateSecurity.isValidVersion("0.3.4"))
        assertFalse(AppUpdateSecurity.isValidVersion("latest"))
        assertFalse(AppUpdateSecurity.isValidVersion("../0.3.4"))
        assertFalse(AppUpdateSecurity.isValidVersion("0.3"))
        assertFalse(AppUpdateSecurity.isValidVersion("999999999999.3.4"))
    }

    @Test fun acceptsOnlyOfficialHttpsReleaseAssetUrls() {
        assertTrue(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "http://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://example.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://github.com.evil.example/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://attacker@github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/other.apk"
            )
        )
        assertFalse(
            AppUpdateSecurity.isTrustedReleaseUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk?redirect=evil"
            )
        )
    }

    @Test fun rejectsMissingEmptyAndOversizedApkAssets() {
        val limit = 250L * 1024 * 1024
        assertTrue(AppUpdateSecurity.isValidApkSize(1024L, limit))
        assertTrue(AppUpdateSecurity.isValidApkSize(limit, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(0L, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(-1L, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(limit + 1L, limit))
    }

    @Test fun acceptsOnlyWellFormedSha256Digests() {
        val expected = "a".repeat(64)
        assertEquals(expected, AppUpdateSecurity.normalizeSha256("sha256:$expected"))
        assertEquals(expected, AppUpdateSecurity.normalizeSha256(expected))
        assertNull(AppUpdateSecurity.normalizeSha256("sha256:1234"))
        assertNull(AppUpdateSecurity.normalizeSha256("z".repeat(64)))
    }

    @Test fun computesStreamingSha256ForDownloadedArtifact() {
        val file = File.createTempFile("jarvis-update-test", ".bin")
        try {
            file.writeText("abc")
            assertEquals(
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                AppUpdateSecurity.sha256(file)
            )
        } finally {
            file.delete()
        }
    }
}
