package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisScreenTapPolicyTest {
    private fun candidate(
        text: String,
        description: String = "",
        visible: Boolean = true,
        enabled: Boolean = true,
        clickable: Boolean = true
    ) = JarvisTapCandidate(text, description, visible, enabled, clickable)

    @Test fun permitsReviewedNavigationAndCommonAppSections() {
        listOf(
            "Search", "Menu", "Open menu", "More", "Next result", "Back", "Home",
            "Settings", "Preferences", "Account", "Profile", "Messages", "Chats",
            "Calls", "Contacts", "Photos", "Gallery", "Camera", "Videos", "Files",
            "Downloads", "Documents", "Music", "Library", "Bookmarks", "Tabs",
            "Notifications", "History", "Help", "Accessibility", "Display",
            "Sound", "Battery", "Storage", "Bluetooth", "Wi-Fi", "Location",
            "تلاش", "مینو کھولیں", "اگلا نتیجہ", "واپس", "ہوم", "ترتیبات", "چیٹس"
        ).forEach { assertTrue("Expected safe navigation label: $it", JarvisScreenTapPolicy.mayTap(it)) }
    }

    @Test fun rejectsConsequentialAndUnknownLabelsByDefault() {
        listOf(
            "Send", "Submit", "Publish", "Delete", "Pay", "Call", "Allow",
            "Confirm", "Approve", "Share", "Continue", "Yes", "Done",
            "Open WhatsApp", "Send message", "Save changes", "Delete account",
            "تصدیق", "اجازت دیں"
        ).forEach { assertFalse("Must fail closed: $it", JarvisScreenTapPolicy.mayTap(it)) }
    }

    @Test fun rejectsBlankAndOversizedLabels() {
        assertFalse(JarvisScreenTapPolicy.mayTap("  "))
        assertFalse(JarvisScreenTapPolicy.mayTap("x".repeat(101)))
    }

    @Test fun selectsOneExactVisibleEnabledClickableTarget() {
        val candidates = listOf(
            candidate("Search"),
            candidate("Search history"),
            candidate("Open menu")
        )
        assertEquals(0, JarvisScreenTapPolicy.selectUniqueTarget("Search", candidates))
    }

    @Test fun rejectsPartialMatchesAndAmbiguousExactMatches() {
        assertNull(JarvisScreenTapPolicy.selectUniqueTarget(
            "Search", listOf(candidate("Search history"))
        ))
        assertNull(JarvisScreenTapPolicy.selectUniqueTarget(
            "Search", listOf(candidate("Search"), candidate("Search"))
        ))
    }

    @Test fun rejectsHiddenDisabledAndNonClickableTargets() {
        assertNull(JarvisScreenTapPolicy.selectUniqueTarget("Search", listOf(candidate("Search", visible = false))))
        assertNull(JarvisScreenTapPolicy.selectUniqueTarget("Search", listOf(candidate("Search", enabled = false))))
        assertNull(JarvisScreenTapPolicy.selectUniqueTarget("Search", listOf(candidate("Search", clickable = false))))
    }

    @Test fun matchesExactContentDescriptionCaseInsensitively() {
        assertEquals(0, JarvisScreenTapPolicy.selectUniqueTarget(
            "Open menu", listOf(candidate("", description = "OPEN MENU"))
        ))
    }
}
