package com.manekdm13.jarvis

import android.content.Intent
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAppInstallIntentTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun installAndDownloadAliasesPrepareTheSamePlayStoreSearchHandoff() {
        val commands = listOf(
            "install Fiverr" to "Fiverr",
            "install app Fiverr" to "Fiverr",
            "download Fiverr" to "Fiverr",
            "download app Fiverr" to "Fiverr"
        )

        commands.forEach { (command, appName) ->
            val action = requireNotNull(resolvePhoneAction(context, command)?.first)
            assertEquals(Intent.ACTION_VIEW, action.intent.action)
            assertEquals("https", action.intent.data?.scheme)
            assertEquals("play.google.com", action.intent.data?.host)
            assertEquals("/store/search", action.intent.data?.path)
            assertEquals(appName, action.intent.data?.getQueryParameter("q"))
            assertEquals("apps", action.intent.data?.getQueryParameter("c"))
            assertTrue(action.explanation.contains("tap Install yourself"))
        }
    }

    @Test
    fun knownAppsHaveExplicitPackageMappingsForPostInstallVerification() {
        assertEquals("com.upwork.android.apps.main", expectedPackageForApp("Upwork"))
        assertEquals("com.fiverr.fiverr", expectedPackageForApp("Fiverr"))
        assertEquals("com.instagram.android", expectedPackageForApp("Instagram"))
        assertEquals("com.zhiliaoapp.musically", expectedPackageForApp("TikTok"))
    }

    @Test
    fun unknownAppStillOpensSearchButNeverGetsAGuessedPackage() {
        val action = requireNotNull(resolvePhoneAction(context, "install Example Productivity App")?.first)

        assertEquals("Example Productivity App", action.intent.data?.getQueryParameter("q"))
        assertNull(action.expectedPackageName)
        assertTrue(action.explanation.contains("Automatic installation detection is not available"))
    }
}
