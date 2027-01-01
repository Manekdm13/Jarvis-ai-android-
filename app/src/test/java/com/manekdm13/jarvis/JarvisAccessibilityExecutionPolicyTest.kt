package com.manekdm13.jarvis

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAccessibilityExecutionPolicyTest {
    @Test
    fun autonomousMissionsAndBackgroundWorkCannotUseAccessibility() {
        val origins = listOf(
            JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
            JarvisAccessibilityExecutionOrigin.BACKGROUND
        )
        val actions = JarvisAccessibilityAction.values()
        origins.forEach { origin ->
            actions.forEach { action ->
                assertFalse(
                    "Origin $origin must not execute Accessibility action $action.",
                    JarvisAccessibilityExecutionPolicy.allows(origin, action, userApproved = true)
                )
            }
        }
    }

    @Test
    fun directUserRequestsMayReadScrollAndNavigate() {
        val origin = JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.READ_SCREEN))
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.SCROLL))
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.GLOBAL_NAVIGATION))
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.REQUEST_TEXT_ENTRY_APPROVAL))
    }

    @Test
    fun tapAndTextEntryRequireFreshUserApproval() {
        val origin = JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT
        assertFalse(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TAP))
        assertFalse(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TYPE_TEXT))
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TAP, userApproved = true))
        assertTrue(JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TYPE_TEXT, userApproved = true))
    }
}
