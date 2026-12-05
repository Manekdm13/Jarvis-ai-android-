package com.manekdm13.jarvis

import android.accessibilityservice.AccessibilityService
import android.os.Bundle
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
        while (queue.isNotEmpty() && lines.size < 160) {
            val node = queue.removeFirst()
            val text = node.text?.toString()?.trim().orEmpty()
            val desc = node.contentDescription?.toString()?.trim().orEmpty()
            val value = when {
                text.isNotBlank() && desc.isNotBlank() && !text.equals(desc, true) -> "$text ($desc)"
                text.isNotBlank() -> text
                else -> desc
            }
            if (value.isNotBlank() && lines.lastOrNull() != value) lines.add(value)
            for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
        }
        return lines.distinct().take(100).joinToString("\n").ifBlank { "No readable text is exposed on this screen." }
    }

    /**
     * Replaces text only in the currently focused editable field.
     * This primitive never presses Send, Submit, Enter, or any other action button.
     */
    private fun setFocusedText(text: String): Boolean {
        if (text.length > MAX_TYPED_TEXT_CHARS) return false
        val root = rootInActiveWindow ?: return false
        val target = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return false
        if (!target.isEditable || !target.isEnabled || !target.isVisibleToUser) return false
        if (!JarvisTextEntryPolicy.mayType(text, userApproved = true, isPasswordField = target.isPassword)) return false
        val arguments = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        return target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)
    }

    fun clickText(label: String): Boolean {
        val root = rootInActiveWindow ?: return false
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        while (queue.isNotEmpty()) {
            val target = queue.removeFirst()
            val text = target.text?.toString().orEmpty()
            val desc = target.contentDescription?.toString().orEmpty()
            if (text.contains(label, true) || desc.contains(label, true)) {
                var node: AccessibilityNodeInfo? = target
                while (node != null) {
                    if (node.isClickable) return node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
                    node = node.parent
                }
                return target.performAction(AccessibilityNodeInfo.ACTION_CLICK)
            }
            for (i in 0 until target.childCount) target.getChild(i)?.let(queue::addLast)
        }
        return false
    }

    fun scroll(forward: Boolean): Boolean {
        val root = rootInActiveWindow ?: return false
        val queue = ArrayDeque<AccessibilityNodeInfo>()
        queue.add(root)
        while (queue.isNotEmpty()) {
            val node = queue.removeFirst()
            if (node.isScrollable) return node.performAction(
                if (forward) AccessibilityNodeInfo.ACTION_SCROLL_FORWARD else AccessibilityNodeInfo.ACTION_SCROLL_BACKWARD
            )
            for (i in 0 until node.childCount) node.getChild(i)?.let(queue::addLast)
        }
        return false
    }

    companion object {
        private const val MAX_TYPED_TEXT_CHARS = 10_000
        @Volatile private var instance: JarvisAccessibilityService? = null
        fun isRunning(): Boolean = instance != null
        fun readScreen(): String = instance?.readVisibleScreen()
            ?: "Accessibility access is not enabled. Enable JARVIS in Android Settings → Accessibility."
        fun tapText(label: String): Boolean = instance?.clickText(label) ?: false
        /** Call only after the task's user-approval checkpoint has been satisfied. */
        fun typeIntoFocusedField(text: String, userApproved: Boolean): Boolean {
            if (!JarvisTextEntryPolicy.mayType(text, userApproved, isPasswordField = false)) return false
            return instance?.setFocusedText(text) ?: false
        }
        fun scroll(forward: Boolean): Boolean = instance?.scroll(forward) ?: false
        fun globalBack(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK) ?: false
        fun globalHome(): Boolean = instance?.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME) ?: false
    }
}
