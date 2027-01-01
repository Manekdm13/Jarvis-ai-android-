package com.manekdm13.jarvis

import android.accessibilityservice.AccessibilityService
import android.os.Bundle
import android.graphics.Color
import android.graphics.PixelFormat
import android.graphics.drawable.GradientDrawable
import android.view.Gravity
import android.view.View
import android.view.WindowManager
import android.widget.Button
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import java.util.ArrayDeque

/** User-enabled bridge for explicit, user-directed Android UI assistance. */
class JarvisAccessibilityService : AccessibilityService() {
    private var dismissPendingApproval: (() -> Unit)? = null

    override fun onServiceConnected() { super.onServiceConnected(); instance = this }
    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
    override fun onInterrupt() = Unit
    override fun onDestroy() {
        dismissPendingApproval?.invoke()
        dismissPendingApproval = null
        if (instance === this) instance = null
        super.onDestroy()
    }

    private fun readVisibleScreen(): String {
        if (!hasDisclosureConsent()) return "Review and accept the in-app screen-access disclosure before using Accessibility."
        val root = rootInActiveWindow ?: return "No accessible screen is currently available."
        val lines = ArrayList<String>()
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        try {
            while (queue.isNotEmpty() && lines.size < 160) {
                val node = queue.removeFirst()
                try {
                    // Never expose password/PIN fields or their child nodes to
                    // chat/voice context, even on an explicit screen-read request.
                    if (node.isPassword) continue
                    val text = node.text?.toString()?.trim().orEmpty()
                    val desc = node.contentDescription?.toString()?.trim().orEmpty()
                    val value = when {
                        text.isNotBlank() && desc.isNotBlank() && !text.equals(desc, true) -> "$text ($desc)"
                        text.isNotBlank() -> text
                        else -> desc
                    }
                    if (value.isNotBlank() && lines.lastOrNull() != value) lines.add(value)
                    for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
                } finally {
                    node.recycle()
                }
            }
        } finally {
            while (queue.isNotEmpty()) runCatching { queue.removeFirst().recycle() }
        }
        return lines.distinct().take(100).joinToString("\n").ifBlank { "No readable text is exposed on this screen." }
    }

    /**
     * Replaces text only in the currently focused editable field.
     * This primitive never presses Send, Submit, Enter, or any other action button.
     */
    private fun setFocusedText(
        text: String,
        expectedTarget: AccessibilityNodeInfo? = null,
        origin: JarvisAccessibilityExecutionOrigin,
        userApproved: Boolean,
    ): Boolean {
        if (!hasDisclosureConsent()) return false
        if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TYPE_TEXT, userApproved)) return false
        if (text.length > MAX_TYPED_TEXT_CHARS) return false
        val root = rootInActiveWindow ?: return false
        var target: AccessibilityNodeInfo? = null
        try {
            // Never type into JARVIS itself: approval is shown in a non-focusable accessibility overlay.
            if (root.packageName?.toString() == packageName) return false
            val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
            target = focused
            if (expectedTarget != null && focused != expectedTarget) return false
            if (focused.packageName?.toString() == packageName) return false
            if (!focused.isEditable || !focused.isEnabled || !focused.isVisibleToUser) return false
            if (!JarvisTextEntryPolicy.mayType(text, userApproved = true, isPasswordField = focused.isPassword)) return false
            val arguments = Bundle().apply {
                putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
            }
            return focused.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)
        } finally {
            target?.recycle()
            root.recycle()
        }
    }

    /** Shows a touchable but non-focusable approval surface over the target app. */
    private fun showTextEntryApproval(
        text: String,
        expectedTarget: AccessibilityNodeInfo,
        origin: JarvisAccessibilityExecutionOrigin,
        onResult: (Boolean?) -> Unit,
    ): Boolean {
        if (!hasDisclosureConsent()) return false
        if (text.isBlank() || text.length > MAX_TYPED_TEXT_CHARS) return false
        dismissPendingApproval?.invoke()
        val manager = getSystemService(WINDOW_SERVICE) as WindowManager
        var finished = false
        lateinit var dismiss: () -> Unit
        val container = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(20), dp(16), dp(20), dp(16))
            background = GradientDrawable().apply {
                setColor(Color.rgb(248, 248, 248))
                cornerRadius = dp(18).toFloat()
                setStroke(dp(1), Color.rgb(190, 190, 190))
            }
            elevation = dp(12).toFloat()
        }
        val heading = TextView(this).apply {
            this.text = "Approve text entry"
            textSize = 18f
            setTextColor(Color.rgb(20, 20, 20))
        }
        val instructions = TextView(this).apply {
            this.text = "JARVIS will enter this exact text in the currently focused field. It will not press Enter, Send, or Submit. Password fields are blocked."
            textSize = 14f
            setTextColor(Color.rgb(55, 55, 55))
            setPadding(0, dp(8), 0, dp(8))
        }
        val preview = TextView(this).apply {
            this.text = text
            textSize = 15f
            setTextColor(Color.BLACK)
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(Color.WHITE)
                cornerRadius = dp(8).toFloat()
                setStroke(dp(1), Color.LTGRAY)
            }
        }
        val scroll = ScrollView(this).apply {
            addView(preview)
            layoutParams = LinearLayout.LayoutParams(
                LinearLayout.LayoutParams.MATCH_PARENT, dp(112)
            )
        }
        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
        }
        lateinit var overlay: View
        fun finish(approved: Boolean) {
            if (finished) return
            finished = true
            if (dismissPendingApproval === dismiss) dismissPendingApproval = null
            runCatching { manager.removeView(overlay) }
            // Removing the non-focusable overlay leaves the underlying app's input focus intact.
            try {
                onResult(if (approved) setFocusedText(text, expectedTarget, origin, userApproved = true) else null)
            } finally {
                expectedTarget.recycle()
            }
        }
        dismiss = { finish(false) }
        dismissPendingApproval = dismiss
        val deny = Button(this).apply {
            this.text = "Deny"
            setOnClickListener { finish(false) }
        }
        val approve = Button(this).apply {
            this.text = "Approve once"
            setOnClickListener { finish(true) }
        }
        actions.addView(deny)
        actions.addView(approve)
        container.addView(heading)
        container.addView(instructions)
        container.addView(scroll)
        container.addView(actions)
        overlay = container
        val params = WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.WRAP_CONTENT,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
                WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN,
            PixelFormat.TRANSLUCENT
        ).apply {
            gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
            y = dp(24)
        }
        return try {
            manager.addView(overlay, params)
            true
        } catch (_: Exception) {
            if (dismissPendingApproval === dismiss) dismissPendingApproval = null
            expectedTarget.recycle()
            false
        }
    }

    private fun hasDisclosureConsent(): Boolean = runCatching {
        getSharedPreferences("jarvis_settings", MODE_PRIVATE)
            .getBoolean(CONSENT_PREFERENCE_KEY, false)
    }.getOrDefault(false)

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    /**
     * Generic taps are navigation-only. Resolve one exact target to one visible,
     * enabled clickable ancestor, and verify the active window has not changed.
     */
    private fun clickText(label: String): Boolean {
        if (!hasDisclosureConsent()) return false
        val root = rootInActiveWindow ?: return false
        return try {
            JarvisAccessibilityTapResolver.performTap(
                root,
                label,
                activeWindowId = {
                    val activeRoot = rootInActiveWindow
                    if (activeRoot == null) {
                        -1
                    } else {
                        try {
                            activeRoot.windowId
                        } finally {
                            activeRoot.recycle()
                        }
                    }
                }
            )
        } finally {
            root.recycle()
        }
    }

    private fun scroll(forward: Boolean): Boolean {
        if (!hasDisclosureConsent()) return false
        val root = rootInActiveWindow ?: return false
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        try {
            while (queue.isNotEmpty()) {
                val node = queue.removeFirst()
                try {
                    if (node.isScrollable) return node.performAction(
                        if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                    )
                    for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
                } finally {
                    node.recycle()
                }
            }
            return false
        } finally {
            while (queue.isNotEmpty()) runCatching { queue.removeFirst().recycle() }
        }
    }


    companion object {
        private const val MAX_TYPED_TEXT_CHARS = 10_000
        @Volatile private var instance: JarvisAccessibilityService? = null
        internal const val CONSENT_PREFERENCE_KEY = "accessibility_disclosure_v1_accepted"
        fun isRunning(): Boolean = instance?.hasDisclosureConsent() == true

        internal fun readScreen(
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
        ): String {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.READ_SCREEN)) {
                return "Screen reading through Accessibility is restricted to direct user requests."
            }
            val service = instance?.takeIf { it.hasDisclosureConsent() }
                ?: return "Review and accept the in-app screen-access disclosure before using Accessibility."
            return service.readVisibleScreen()
        }

        internal fun tapText(
            label: String,
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
            userApproved: Boolean = false,
        ): Boolean {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.TAP, userApproved)) return false
            val service = instance?.takeIf { it.hasDisclosureConsent() } ?: return false
            return service.clickText(label)
        }

        /** The approval surface does not take input focus away from the target app. */
        internal fun requestTextEntryApproval(
            text: String,
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
            onResult: (Boolean?) -> Unit,
        ): Boolean {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.REQUEST_TEXT_ENTRY_APPROVAL)) return false
            if (text.isBlank() || text.length > MAX_TYPED_TEXT_CHARS) return false
            if (!JarvisTextEntryPolicy.mayType(text, userApproved = true, isPasswordField = false)) return false
            val service = instance?.takeIf { it.hasDisclosureConsent() } ?: return false
            val root = service.rootInActiveWindow ?: return false
            var focused: AccessibilityNodeInfo? = null
            try {
                if (root.packageName?.toString() == service.packageName) return false
                val input = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
                focused = input
                if (!input.isEditable || !input.isEnabled || !input.isVisibleToUser || input.isPassword) return false
                val snapshot = AccessibilityNodeInfo.obtain(input)
                return service.showTextEntryApproval(text, snapshot, origin, onResult)
            } finally {
                focused?.recycle()
                root.recycle()
            }
        }

        internal fun scroll(
            forward: Boolean,
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
        ): Boolean {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.SCROLL)) return false
            val service = instance?.takeIf { it.hasDisclosureConsent() } ?: return false
            return service.scroll(forward)
        }

        internal fun globalBack(
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
        ): Boolean {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.GLOBAL_NAVIGATION)) return false
            val service = instance?.takeIf { it.hasDisclosureConsent() } ?: return false
            return service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
        }

        internal fun globalHome(
            origin: JarvisAccessibilityExecutionOrigin = JarvisAccessibilityExecutionOrigin.AUTONOMOUS_MISSION,
        ): Boolean {
            if (!JarvisAccessibilityExecutionPolicy.allows(origin, JarvisAccessibilityAction.GLOBAL_NAVIGATION)) return false
            val service = instance?.takeIf { it.hasDisclosureConsent() } ?: return false
            return service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)
        }
    }
}


/** Shared by the live service and Android instrumentation tests. */
internal object JarvisAccessibilityTapResolver {
    fun performTap(
        root: AccessibilityNodeInfo,
        label: String,
        activeWindowId: () -> Int,
        performAction: (AccessibilityNodeInfo) -> Boolean = { node ->
            node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
        }
    ): Boolean {
        val ownedNodes = java.util.Collections.newSetFromMap(
            java.util.IdentityHashMap<AccessibilityNodeInfo, Boolean>()
        )
        try {
            fun activeWindowMatches(): Boolean =
                runCatching { activeWindowId() == root.windowId }.getOrDefault(false)
            if (!JarvisScreenTapPolicy.mayTap(label) || !activeWindowMatches()) return false
            val queue = ArrayDeque<AccessibilityNodeInfo>()
            val targets = ArrayList<Pair<AccessibilityNodeInfo, JarvisTapCandidate>>()
            queue.add(root)

            while (queue.isNotEmpty()) {
                val matchedNode = queue.removeFirst()
                val text = matchedNode.text?.toString()?.trim().orEmpty()
                val description = matchedNode.contentDescription?.toString()?.trim().orEmpty()
                val exactLabelMatch = text.equals(label.trim(), ignoreCase = true) ||
                    description.equals(label.trim(), ignoreCase = true)

                if (exactLabelMatch && matchedNode.isVisibleToUser && matchedNode.isEnabled) {
                    var clickableAncestor: AccessibilityNodeInfo? = matchedNode
                    while (clickableAncestor != null && !clickableAncestor.isClickable) {
                        val parent = clickableAncestor.parent
                        if (parent != null) ownedNodes.add(parent)
                        clickableAncestor = parent
                    }
                    val actionTarget = clickableAncestor
                    if (actionTarget != null &&
                        actionTarget.isClickable &&
                        actionTarget.isVisibleToUser &&
                        actionTarget.isEnabled &&
                        targets.none { it.first == actionTarget }
                    ) {
                        targets.add(
                            actionTarget to JarvisTapCandidate(
                                text = text,
                                contentDescription = description,
                                visible = matchedNode.isVisibleToUser && actionTarget.isVisibleToUser,
                                enabled = matchedNode.isEnabled && actionTarget.isEnabled,
                                clickable = actionTarget.isClickable
                            )
                        )
                    }
                }

                for (index in 0 until matchedNode.childCount) {
                    matchedNode.getChild(index)?.let { child ->
                        ownedNodes.add(child)
                        queue.addLast(child)
                    }
                }
            }

            val selectedIndex = JarvisScreenTapPolicy.selectUniqueTarget(label, targets.map { it.second })
                ?: return false
            val actionTarget = targets[selectedIndex].first
            if (!activeWindowMatches() ||
                !actionTarget.isVisibleToUser ||
                !actionTarget.isEnabled ||
                !actionTarget.isClickable
            ) return false
            return performAction(actionTarget)
        } finally {
            ownedNodes.forEach { node -> runCatching { node.recycle() } }
        }
    }
}
