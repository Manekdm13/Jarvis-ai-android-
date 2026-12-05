package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisTextEntryPolicyTest {
    @Test fun requiresExplicitApproval() {
        assertFalse(JarvisTextEntryPolicy.mayType("search query", userApproved = false))
        assertTrue(JarvisTextEntryPolicy.mayType("search query", userApproved = true))
    }

    @Test fun rejectsBlankText() {
        assertFalse(JarvisTextEntryPolicy.mayType("", userApproved = true))
        assertFalse(JarvisTextEntryPolicy.mayType("   ", userApproved = true))
    }

    @Test fun rejectsOversizedText() {
        assertFalse(JarvisTextEntryPolicy.mayType("x".repeat(JarvisTextEntryPolicy.MAX_TEXT_CHARS + 1), true))
        assertTrue(JarvisTextEntryPolicy.mayType("x".repeat(JarvisTextEntryPolicy.MAX_TEXT_CHARS), true))
    }
}
