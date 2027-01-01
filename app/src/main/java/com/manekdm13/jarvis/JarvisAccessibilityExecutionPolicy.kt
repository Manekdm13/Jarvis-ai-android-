package com.manekdm13.jarvis

/**
 * AccessibilityService is not a general-purpose autonomous execution backend.
 * Only direct chat requests may reach the narrow, user-visible UI bridge.
 */
internal enum class JarvisAccessibilityExecutionOrigin {
    USER_DIRECTED_CHAT,
    AUTONOMOUS_MISSION,
    BACKGROUND,
}

internal enum class JarvisAccessibilityAction {
    READ_SCREEN,
    SCROLL,
    GLOBAL_NAVIGATION,
    REQUEST_TEXT_ENTRY_APPROVAL,
    TAP,
    TYPE_TEXT,
}

internal object JarvisAccessibilityExecutionPolicy {
    fun allows(
        origin: JarvisAccessibilityExecutionOrigin,
        action: JarvisAccessibilityAction,
        userApproved: Boolean = false,
    ): Boolean {
        if (origin != JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT) return false
        return when (action) {
            JarvisAccessibilityAction.TAP,
            JarvisAccessibilityAction.TYPE_TEXT -> userApproved
            JarvisAccessibilityAction.READ_SCREEN,
            JarvisAccessibilityAction.SCROLL,
            JarvisAccessibilityAction.GLOBAL_NAVIGATION,
            JarvisAccessibilityAction.REQUEST_TEXT_ENTRY_APPROVAL -> true
        }
    }
}
