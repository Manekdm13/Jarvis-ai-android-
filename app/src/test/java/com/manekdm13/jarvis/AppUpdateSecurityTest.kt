package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import kotlinx.coroutines.runBlocking

class AppUpdateSecurityTest {
    @Test
    fun acceptsOnlyBoundedSemanticVersionTriples() {
        assertTrue(AppUpdateSecurity.isValidVersion("0.3.4"))
        assertTrue(AppUpdateSecurity.isValidVersion("9999.99.99"))
        assertFalse(AppUpdateSecurity.isValidVersion("10000.0.0"))
        assertFalse(AppUpdateSecurity.isValidVersion("0.100.0"))
        assertFalse(AppUpdateSecurity.isValidVersion("0.0.100"))
        assertFalse(AppUpdateSecurity.isValidVersion("01.3.4"))
        assertFalse(AppUpdateSecurity.isValidVersion("latest"))
        assertFalse(AppUpdateSecurity.isValidVersion("../0.3.4"))
        assertFalse(AppUpdateSecurity.isValidVersion("0.3"))
        assertFalse(AppUpdateSecurity.isValidVersion("999999999999.3.4"))
    }

    @Test
    fun acceptsOnlyExactOfficialReleaseAssetUrlForTheVersion() {
        assertTrue(AppUpdateSecurity.isTrustedReleaseUrl(
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk",
            "0.3.4"
        ))
        val rejected = listOf(
            "http://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk",
            "https://github.com.evil.example/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk",
            "https://attacker@github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.5/app-release.apk",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/other.apk",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.4/app-release.apk?redirect=evil"
        )
        rejected.forEach { assertFalse(AppUpdateSecurity.isTrustedReleaseUrl(it, "0.3.4")) }
    }

    @Test
    fun rejectsMissingMalformedAndOversizedAssets() {
        val limit = 250L * 1024 * 1024
        assertTrue(AppUpdateSecurity.isValidApkSize(1024L, limit))
        assertTrue(AppUpdateSecurity.isValidApkSize(limit, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(0L, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(-1L, limit))
        assertFalse(AppUpdateSecurity.isValidApkSize(limit + 1L, limit))
        assertEquals("a".repeat(64), AppUpdateSecurity.normalizeSha256("sha256:" + "a".repeat(64)))
        assertNull(AppUpdateSecurity.normalizeSha256("sha256:1234"))
        assertNull(AppUpdateSecurity.normalizeSha256("z".repeat(64)))
    }

    @Test
    fun computesStreamingSha256ForDownloadedArtifact() = runBlocking {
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
