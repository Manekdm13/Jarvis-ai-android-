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

    @Test fun rejectsPasswordFields() {
        assertFalse(JarvisTextEntryPolicy.mayType("secret", userApproved = true, isPasswordField = true))
        assertTrue(JarvisTextEntryPolicy.mayType("ordinary text", userApproved = true, isPasswordField = false))
    }

    @Test fun rejectsOversizedText() {
        assertFalse(JarvisTextEntryPolicy.mayType("x".repeat(JarvisTextEntryPolicy.MAX_TEXT_CHARS + 1), true))
        assertTrue(JarvisTextEntryPolicy.mayType("x".repeat(JarvisTextEntryPolicy.MAX_TEXT_CHARS), true))
    }
}
