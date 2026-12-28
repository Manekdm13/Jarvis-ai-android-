package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAppLaunchResolverTest {
    private val apps = listOf(
        JarvisLaunchableApp("WhatsApp", "com.whatsapp", "com.whatsapp.HomeActivity"),
        JarvisLaunchableApp("Chrome", "com.android.chrome", "com.google.android.apps.chrome.Main"),
        JarvisLaunchableApp("Google Maps", "com.google.android.apps.maps", "com.google.android.maps.MapsActivity"),
        JarvisLaunchableApp("Maps Beta", "com.example.maps.beta", "com.example.maps.beta.MainActivity")
    )

    @Test
    fun exactCaseInsensitiveLabelResolvesOneInstalledApp() {
        val selected = JarvisAppLaunchResolver.select("  whatsapp ", apps)
        assertTrue(selected is JarvisAppLaunchSelection.Exact)
        assertEquals("com.whatsapp", (selected as JarvisAppLaunchSelection.Exact).app.packageName)
    }

    @Test
    fun packageNameResolvesAnOtherwiseAmbiguousLauncherLabel() {
        val selected = JarvisAppLaunchResolver.select("com.google.android.apps.maps", apps)
        assertTrue(selected is JarvisAppLaunchSelection.Exact)
        assertEquals("Google Maps", (selected as JarvisAppLaunchSelection.Exact).app.label)
    }

    @Test
    fun partialLabelNeverLaunchesAutomaticallyAndShowsPackageOptions() {
        val selected = JarvisAppLaunchResolver.select("maps", apps)
        assertTrue(selected is JarvisAppLaunchSelection.Ambiguous)
        assertEquals(
            listOf(
                "Google Maps — com.google.android.apps.maps",
                "Maps Beta — com.example.maps.beta"
            ),
            (selected as JarvisAppLaunchSelection.Ambiguous).labels
        )
    }

    @Test
    fun unknownOrBlankLabelsAreNotFound() {
        assertEquals(JarvisAppLaunchSelection.NotFound, JarvisAppLaunchResolver.select("   ", apps))
        assertEquals(JarvisAppLaunchSelection.NotFound, JarvisAppLaunchResolver.select("nonexistent", apps))
    }

    @Test
    fun oversizedAppNameIsRejected() {
        assertEquals(JarvisAppLaunchSelection.NotFound, JarvisAppLaunchResolver.select("x".repeat(121), apps))
    }

    @Test
    fun duplicateLauncherEntriesWithinOnePackageRemainOneAppChoice() {
        val duplicateEntry = apps + JarvisLaunchableApp(
            "WhatsApp", "com.whatsapp", "com.whatsapp.ShareActivity"
        )
        val selected = JarvisAppLaunchResolver.select("WhatsApp", duplicateEntry)
        assertTrue(selected is JarvisAppLaunchSelection.Exact)
        assertEquals("com.whatsapp", (selected as JarvisAppLaunchSelection.Exact).app.packageName)
    }
}
