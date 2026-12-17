package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class JarvisInstalledAppMatcherTest {
    private val apps = listOf(
        JarvisLaunchableApp("com.whatsapp", "WhatsApp"),
        JarvisLaunchableApp("com.google.android.youtube", "YouTube"),
        JarvisLaunchableApp("com.example.work", "Work Portal"),
        JarvisLaunchableApp("com.example.personal", "Work Portal")
    )

    @Test
    fun matchesExactDisplayNameIgnoringCaseAndPunctuation() {
        assertEquals(
            listOf("com.whatsapp"),
            JarvisInstalledAppMatcher.exactMatches("  OPEN? ", listOf(
                JarvisLaunchableApp("com.whatsapp", "Open!")
            )).map { it.packageName }
        )
        assertEquals(
            listOf("com.whatsapp"),
            JarvisInstalledAppMatcher.exactMatches("wHaTsApP", apps).map { it.packageName }
        )
    }

    @Test
    fun reportsAmbiguousLabelsInsteadOfChoosingAnApp() {
        assertEquals(
            setOf("com.example.personal", "com.example.work"),
            JarvisInstalledAppMatcher.exactMatches("work portal", apps).map { it.packageName }.toSet()
        )
    }

    @Test
    fun partialSearchFindsAppsWithoutAuthorizingLaunch() {
        assertEquals(
            setOf("com.google.android.youtube", "com.whatsapp"),
            JarvisInstalledAppMatcher.partialMatches("oo", apps + JarvisLaunchableApp("com.example.foo", "Foo"))
                .map { it.packageName }.toSet().intersect(setOf("com.whatsapp", "com.google.android.youtube"))
        )
        assertEquals(emptyList<JarvisLaunchableApp>(), JarvisInstalledAppMatcher.partialMatches("x", apps))
    }

    @Test
    fun supportsExactPackageSuffixAndRejectsFuzzyMatches() {
        assertEquals(
            listOf("com.google.android.youtube"),
            JarvisInstalledAppMatcher.exactMatches("youtube", apps).map { it.packageName }
        )
        assertEquals(emptyList<JarvisLaunchableApp>(), JarvisInstalledAppMatcher.exactMatches("you", apps))
        assertEquals(emptyList<JarvisLaunchableApp>(), JarvisInstalledAppMatcher.exactMatches("   ", apps))
    }
}
