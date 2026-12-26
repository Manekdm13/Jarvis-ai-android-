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
    override fun onServiceConnected() { super.onServiceConnected(); instance = this }
    override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
    override fun onInterrupt() = Unit
    override fun onDestroy() { if (instance === this) instance = null; super.onDestroy() }

    fun readVisibleScreen(): String {
        val root = rootInActiveWindow ?: return "No accessible screen is currently available."
        val lines = ArrayList<String>()
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var scannedNodes = 0
        try {
            while (queue.isNotEmpty() && lines.size < 160 && scannedNodes < MAX_ACCESSIBILITY_SCAN_NODES) {
                scannedNodes++
                val node = queue.removeFirst()
                try {
                    // Never surface values from password fields, even on an explicit screen read.
                    if (!node.isPassword && node.isVisibleToUser) {
                        val text = node.text?.toString()?.trim().orEmpty()
                        val desc = node.contentDescription?.toString()?.trim().orEmpty()
                        val value = when {
                            text.isNotBlank() && desc.isNotBlank() && !text.equals(desc, true) -> "$text ($desc)"
                            text.isNotBlank() -> text
                            else -> desc
                        }
                        if (value.isNotBlank() && lines.lastOrNull() != value) lines.add(value)
                    }
                    for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
                } finally {
                    if (node !== root) node.recycle()
                }
            }
            if (queue.isNotEmpty()) {
                lines.add("Screen read was safely truncated at $MAX_ACCESSIBILITY_SCAN_NODES accessibility nodes.")
            }
        } finally {
            while (queue.isNotEmpty()) {
                val remaining = queue.removeFirst()
                if (remaining !== root) remaining.recycle()
            }
            root.recycle()
        }
        return lines.distinct().take(101).joinToString("\n")
            .ifBlank { "No readable text is exposed on this screen." }
    }

    /**
     * Replaces text only in the currently focused editable field.
     * This primitive never presses Send, Submit, Enter, or any other action button.
     */
    private fun setFocusedText(text: String, expectedTarget: AccessibilityNodeInfo? = null): Boolean {
        if (text.length > MAX_TYPED_TEXT_CHARS) return false
        val root = rootInActiveWindow ?: return false
        try {
            // Never type into JARVIS itself: approval is shown in a non-focusable accessibility overlay.
            if (root.packageName?.toString() == packageName) return false
            val target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
            try {
                if (expectedTarget != null && target != expectedTarget) return false
                if (target.packageName?.toString() == packageName) return false
                if (!target.isEditable || !target.isEnabled || !target.isVisibleToUser) return false
                if (!JarvisTextEntryPolicy.mayType(text, userApproved = true, isPasswordField = target.isPassword)) return false
                val arguments = Bundle().apply {
                    putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
                }
                return target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)
            } finally {
                target.recycle()
            }
        } finally {
            root.recycle()
        }
    }

    /** Shows a touchable but non-focusable approval surface over the target app. */
    private fun showTextEntryApproval(text: String, expectedTarget: AccessibilityNodeInfo, onResult: (Boolean?) -> Unit): Boolean {
        if (text.isBlank() || text.length > MAX_TYPED_TEXT_CHARS) return false
        val manager = getSystemService(WINDOW_SERVICE) as WindowManager
        var finished = false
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
            runCatching { manager.removeView(overlay) }
            // Removing the non-focusable overlay leaves the underlying app's input focus intact.
            try {
                onResult(if (approved) setFocusedText(text, expectedTarget) else null)
            } finally {
                expectedTarget.recycle()
            }
        }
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
            expectedTarget.recycle()
            false
        }
    }

    /**
     * Shows a non-focusable approval panel over the current target app. Approval
     * is bound to the active window ID captured before the panel was displayed.
     */
    private fun showTapApproval(
        label: String,
        expectedWindowId: Int,
        onResult: (Boolean?) -> Unit
    ): Boolean {
        if (!JarvisScreenTapPolicy.mayTap(label)) return false
        val manager = getSystemService(WINDOW_SERVICE) as WindowManager
        var finished = false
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
            text = "Approve screen navigation"
            textSize = 18f
            setTextColor(Color.rgb(20, 20, 20))
        }
        val instructions = TextView(this).apply {
            text = "JARVIS will tap one exact, unique, visible and enabled navigation control in the app behind this panel. It will not tap Send, Submit, Pay, Delete, Publish or permission controls."
            textSize = 14f
            setTextColor(Color.rgb(55, 55, 55))
            setPadding(0, dp(8), 0, dp(8))
        }
        val preview = TextView(this).apply {
            text = label
            textSize = 16f
            setTextColor(Color.BLACK)
            setPadding(dp(10), dp(8), dp(10), dp(8))
            background = GradientDrawable().apply {
                setColor(Color.WHITE)
                cornerRadius = dp(8).toFloat()
                setStroke(dp(1), Color.LTGRAY)
            }
        }
        val actions = LinearLayout(this).apply {
            orientation = LinearLayout.HORIZONTAL
            gravity = Gravity.END
        }
        lateinit var overlay: View
        fun finish(approved: Boolean) {
            if (finished) return
            finished = true
            runCatching { manager.removeView(overlay) }
            val result = if (approved) clickText(label, expectedWindowId) else null
            runCatching { onResult(result) }
        }
        val deny = Button(this).apply {
            text = "Deny"
            setOnClickListener { finish(false) }
        }
        val approve = Button(this).apply {
            text = "Approve once"
            setOnClickListener { finish(true) }
        }
        actions.addView(deny)
        actions.addView(approve)
        container.addView(heading)
        container.addView(instructions)
        container.addView(preview)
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
            false
        }
    }

    private fun dp(value: Int): Int = (value * resources.displayMetrics.density).toInt()

    /**
     * Generic taps are navigation-only. Resolve one exact target to one visible,
     * enabled clickable ancestor, and verify the active window has not changed.
     */
    fun clickText(label: String, expectedWindowId: Int? = null): Boolean {
        val root = rootInActiveWindow ?: return false
        val activeWindowId = root.windowId
        if (expectedWindowId != null && activeWindowId != expectedWindowId) {
            root.recycle()
            return false
        }
        return try {
            JarvisAccessibilityTapResolver.performTap(
                root = root,
                label = label,
                activeWindowId = activeWindowId,
                isWindowStillActive = {
                    val active = rootInActiveWindow
                    if (active == null) {
                        false
                    } else {
                        try {
                            active.windowId == activeWindowId
                        } finally {
                            active.recycle()
                        }
                    }
                }
            )
        } finally {
            root.recycle()
        }
    }

    fun scroll(forward: Boolean): Boolean {
        val root = rootInActiveWindow ?: return false
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        var scannedNodes = 0
        try {
            while (queue.isNotEmpty()) {
                scannedNodes++
                if (scannedNodes > MAX_ACCESSIBILITY_SCAN_NODES) return false
                val node = queue.removeFirst()
                try {
                    if (node.isScrollable && node.isVisibleToUser && node.isEnabled) {
                        return node.performAction(
                            if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD
                            else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
                        )
                    }
                    for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
                } finally {
                    if (node !== root) node.recycle()
                }
            }
            return false
        } finally {
            while (queue.isNotEmpty()) {
                val remaining = queue.removeFirst()
                if (remaining !== root) remaining.recycle()
            }
            root.recycle()
        }
    }


    companion object {
        private const val MAX_TYPED_TEXT_CHARS = 10_000
        private const val MAX_ACCESSIBILITY_SCAN_NODES = 800
        @Volatile private var instance: JarvisAccessibilityService? = null
        fun isRunning(): Boolean = instance != null
        fun readScreen(): String = instance?.readVisibleScreen()
            ?: "Accessibility access is not enabled. Enable JARVIS in Android Settings → Accessibility."
        fun tapText(label: String): Boolean = instance?.clickText(label) ?: false
        /** Approval is shown over the target app without transferring input focus. */
        fun requestTapApproval(label: String, onResult: (Boolean?) -> Unit): Boolean {
            if (!JarvisScreenTapPolicy.mayTap(label)) return false
            val service = instance ?: return false
            val root = service.rootInActiveWindow ?: return false
            try {
                if (root.packageName?.toString() == service.packageName) return false
                return service.showTapApproval(label, root.windowId, onResult)
            } finally {
                root.recycle()
            }
        }
        /** The approval surface does not take input focus away from the target app. */
        fun requestTextEntryApproval(text: String, onResult: (Boolean?) -> Unit): Boolean {
            if (text.isBlank() || text.length > MAX_TYPED_TEXT_CHARS) return false
            if (!JarvisTextEntryPolicy.mayType(text, userApproved = true, isPasswordField = false)) return false
            val service = instance ?: return false
            val root = service.rootInActiveWindow ?: return false
            try {
                if (root.packageName?.toString() == service.packageName) return false
                val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
                try {
                    if (!focused.isEditable || !focused.isEnabled || !focused.isVisibleToUser || focused.isPassword) return false
                    val snapshot = AccessibilityNodeInfo.obtain(focused)
                    return service.showTextEntryApproval(text, snapshot, onResult)
                } finally {
                    focused.recycle()
                }
            } finally {
                root.recycle()
            }
        }
        fun typeIntoFocusedField(text: String, userApproved: Boolean): Boolean {
            if (!JarvisTextEntryPolicy.mayType(text, userApproved, isPasswordField = false)) return false
            return instance?.setFocusedText(text) ?: false
        }
        fun scroll(forward: Boolean): Boolean = instance?.scroll(forward) ?: false
        fun globalBack(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK) ?: false
        fun globalHome(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME) ?: false
        fun globalRecents(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_RECENTS) ?: false
        fun globalNotifications(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS) ?: false
        fun globalQuickSettings(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_QUICK_SETTINGS) ?: false
        fun globalPowerDialog(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_POWER_DIALOG) ?: false
    }
}


/** Shared by the live service and Android instrumentation tests. */
internal object JarvisAccessibilityTapResolver {
    private const val MAX_TAP_SCAN_NODES = 800

    fun performTap(
        root: AccessibilityNodeInfo,
        label: String,
        activeWindowId: Int,
        isWindowStillActive: () -> Boolean = { true },
        performAction: (AccessibilityNodeInfo) -> Boolean = { node ->
            node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
        }
    ): Boolean {
        if (!JarvisScreenTapPolicy.mayTap(label) || activeWindowId != root.windowId) return false
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        val targets = ArrayList<Pair<AccessibilityNodeInfo, JarvisTapCandidate>>()
        queue.add(root)
        var scannedNodes = 0

        try {
            while (queue.isNotEmpty()) {
                scannedNodes++
                // Large or pathological accessibility trees fail closed rather than
                // scanning indefinitely or tapping from an incomplete candidate set.
                if (scannedNodes > MAX_TAP_SCAN_NODES) return false
                val node = queue.removeFirst()
                try {
                    val text = if (node.isPassword) "" else node.text?.toString()?.trim().orEmpty()
                    val description = if (node.isPassword) "" else node.contentDescription?.toString()?.trim().orEmpty()
                    val exactLabelMatch = text.equals(label.trim(), ignoreCase = true) ||
                        description.equals(label.trim(), ignoreCase = true)

                    if (exactLabelMatch && node.isVisibleToUser && node.isEnabled) {
                        var clickableAncestor: AccessibilityNodeInfo? = AccessibilityNodeInfo.obtain(node)
                        while (clickableAncestor != null && !clickableAncestor.isClickable) {
                            val parent = clickableAncestor.parent
                            clickableAncestor.recycle()
                            clickableAncestor = parent
                        }
                        val actionTarget = clickableAncestor
                        if (actionTarget != null) {
                            val duplicate = targets.any { it.first == actionTarget }
                            if (actionTarget.isClickable && actionTarget.isVisibleToUser &&
                                actionTarget.isEnabled && !duplicate
                            ) {
                                targets.add(
                                    actionTarget to JarvisTapCandidate(
                                        text = text,
                                        contentDescription = description,
                                        visible = node.isVisibleToUser && actionTarget.isVisibleToUser,
                                        enabled = node.isEnabled && actionTarget.isEnabled,
                                        clickable = actionTarget.isClickable
                                    )
                                )
                            } else {
                                actionTarget.recycle()
                            }
                        }
                    }

                    for (index in 0 until node.childCount) node.getChild(index)?.let(queue::addLast)
                } finally {
                    if (node !== root) node.recycle()
                }
            }

            val selectedIndex = JarvisScreenTapPolicy.selectUniqueTarget(label, targets.map { it.second })
                ?: return false
            if (!isWindowStillActive()) return false
            val actionTarget = targets[selectedIndex].first
            if (!actionTarget.isVisibleToUser || !actionTarget.isEnabled || !actionTarget.isClickable) return false
            // Re-check the active window immediately before the irreversible UI action.
            if (!isWindowStillActive()) return false
            return performAction(actionTarget)
        } finally {
            while (queue.isNotEmpty()) {
                val remaining = queue.removeFirst()
                if (remaining !== root) remaining.recycle()
            }
            targets.forEach { (node, _) -> node.recycle() }
        }
    }
}
