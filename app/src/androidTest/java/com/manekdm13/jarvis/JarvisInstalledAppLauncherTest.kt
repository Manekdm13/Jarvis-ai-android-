package com.manekdm13.jarvis

import android.content.Intent
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Test

class JarvisInstalledAppLauncherTest {
    @Test
    fun openingAnInstalledAppProducesAnApprovalIntentInsteadOfLaunchingImmediately() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val launcherIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        // These labels are handled by dedicated system-action routes before generic app
        // matching. Exclude them so this test always exercises the explicit app-launch path.
        val reservedSystemActions = setOf("settings", "wifi", "bluetooth", "camera", "dialer")
        val launchable = context.packageManager.queryIntentActivities(launcherIntent, 0)
            .mapNotNull { info ->
                val packageName = info.activityInfo?.packageName ?: return@mapNotNull null
                val label = runCatching { info.loadLabel(context.packageManager).toString() }
                    .getOrDefault(packageName)
                packageName to label
            }
            .filterNot { (_, label) ->
                JarvisInstalledAppMatcher.normalize(label) in reservedSystemActions
            }
            .sortedBy { JarvisInstalledAppMatcher.normalize(it.second) }
            .groupBy { JarvisInstalledAppMatcher.normalize(it.second) }
            .values
            .firstOrNull { it.size == 1 }
            ?.single()
        assumeTrue("The emulator must expose at least one launchable app", launchable != null)

        val (packageName, label) = requireNotNull(launchable)
        val result = resolvePhoneAction(context, "open $label")
        assertNotNull("An exact installed app name must resolve to a pending action", result)
        val pending = requireNotNull(result).first
        assertNotNull("Launching must be gated by the existing owner confirmation UI", pending)
        assertEquals("Open $label".lowercase(), pending?.title?.lowercase())
        assertNotNull("The pending action must carry the Android launcher intent", pending?.intent)
        assertNotNull("The launcher component must be explicit", pending?.intent?.component)
        assertEquals(packageName, pending?.intent?.component?.packageName)
    }

    @Test
    fun installRequestOnlyOpensGooglePlaySearchForOwnerApproval() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val result = resolvePhoneAction(context, "Install App Signal")
        assertNotNull(result)
        val pending = requireNotNull(result).first
        assertNotNull("An app install request must stop at the owner approval dialog", pending)
        val intent = requireNotNull(pending).intent
        assertEquals(Intent.ACTION_VIEW, intent.action)
        assertEquals("play.google.com", intent.data?.host)
        assertTrue(intent.data?.path.orEmpty().startsWith("/store/search"))
        assertTrue(pending.explanation.contains("will not sideload or install an app silently"))
    }

    @Test
    fun listingInstalledAppsIsReadOnlyAndDoesNotCreateAPendingAction() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val result = resolvePhoneAction(context, "list apps")
        assertNotNull(result)
        assertNull("Listing apps must not launch or change anything", result?.first)
        assertTrue(result?.second.orEmpty().startsWith("Launchable apps on this device:"))
    }
}
