package com.manekdm13.jarvis

import java.io.ByteArrayInputStream
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class AppUpdaterPolicyTest {
    @Test
    fun acceptsOnlyOfficialHttpsReleaseApkAssets() {
        assertTrue(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v1.2.3/jarvis.apk"
            )
        )
        assertFalse(
            AppUpdater.isTrustedReleaseAssetUrl("https://example.com/jarvis.apk")
        )
        assertFalse(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://github.com/attacker/Jarvis-ai-android-/releases/download/v1.2.3/jarvis.apk"
            )
        )
        assertFalse(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v1.2.3/jarvis.apk?redirect=evil"
            )
        )
        assertFalse(
            AppUpdater.isTrustedReleaseAssetUrl(
                "https://user@github.com/Manekdm13/Jarvis-ai-android-/releases/download/v1.2.3/jarvis.apk"
            )
        )
    }

    @Test
    fun releaseMetadataMustFitTheConfiguredByteLimitAndBeValidUtf8() {
        val valid = """{"tag_name":"v1.2.3"}""".toByteArray(Charsets.UTF_8)
        assertTrue(
            AppUpdater.readBoundedUpdateMetadata(ByteArrayInputStream(valid), valid.size)
                .contains("v1.2.3")
        )
        assertFalse(
            runCatching {
                AppUpdater.readBoundedUpdateMetadata(ByteArrayInputStream(valid), valid.size - 1)
            }.isSuccess
        )
        assertFalse(
            runCatching {
                AppUpdater.readBoundedUpdateMetadata(
                    ByteArrayInputStream(byteArrayOf(0xC3.toByte(), 0x28)),
                    16
                )
            }.isSuccess
        )
    }

    @Test
    fun updateVersionCannotEscapeItsPrivateDownloadFilename() {
        assertTrue(AppUpdater.isSafeVersionName("1.2.3"))
        assertTrue(AppUpdater.isSafeVersionName("1.2.3-rc.1+build.5"))
        assertFalse(AppUpdater.isSafeVersionName("../outside"))
        assertFalse(AppUpdater.isSafeVersionName("1.2.3\\evil"))
        assertFalse(AppUpdater.isSafeVersionName(""))
    }
}
