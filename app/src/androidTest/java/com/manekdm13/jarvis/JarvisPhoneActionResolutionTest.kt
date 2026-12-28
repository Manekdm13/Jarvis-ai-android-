package com.manekdm13.jarvis

import android.provider.Settings
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisPhoneActionResolutionTest {
    private val context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun displaySettingsArePreparedButNotLaunched() {
        val (pending, message) = requireNotNull(resolvePhoneAction(context, "open display settings"))
        assertNotNull(message)
        assertNotNull(pending)
        assertEquals(Settings.ACTION_DISPLAY_SETTINGS, pending?.intent?.action)
        assertEquals("Open display settings", pending?.title)
    }

    @Test
    fun privacyAndSecuritySettingsRequireAnApprovalIntent() {
        val privacy = requireNotNull(resolvePhoneAction(context, "open privacy settings")).first
        val security = requireNotNull(resolvePhoneAction(context, "open security settings")).first
        assertEquals(Settings.ACTION_PRIVACY_SETTINGS, privacy?.intent?.action)
        assertEquals(Settings.ACTION_SECURITY_SETTINGS, security?.intent?.action)
    }

    @Test
    fun appManagementIsOnlyAnAndroidSettingsIntent() {
        val pending = requireNotNull(resolvePhoneAction(context, "manage apps")).first
        assertEquals(Settings.ACTION_MANAGE_APPLICATIONS_SETTINGS, pending?.intent?.action)
    }

    @Test
    fun notificationSettingsUseAPlatformSupportedPublicIntent() {
        val pending = requireNotNull(resolvePhoneAction(context, "open notification settings")).first
        assertNotNull(pending)
        if (android.os.Build.VERSION.SDK_INT >= 33) {
            assertEquals(Settings.ACTION_ALL_APPS_NOTIFICATION_SETTINGS, pending?.intent?.action)
        } else {
            assertEquals(Settings.ACTION_APP_NOTIFICATION_SETTINGS, pending?.intent?.action)
            assertEquals(
                context.packageName,
                pending?.intent?.getStringExtra(Settings.EXTRA_APP_PACKAGE)
            )
        }
    }

    @Test
    fun consequentialUnknownCommandDoesNotProduceAnIntent() {
        assertNull(resolvePhoneAction(context, "send money to this account"))
    }

    @Test
    fun directPhoneActionResolverDoesNotResolveTapsOrExternalSubmission() {
        assertNull(resolvePhoneAction(context, "tap Pay"))
        assertNull(resolvePhoneAction(context, "submit the form"))
        assertNull(resolvePhoneAction(context, "delete all files"))
    }
}
