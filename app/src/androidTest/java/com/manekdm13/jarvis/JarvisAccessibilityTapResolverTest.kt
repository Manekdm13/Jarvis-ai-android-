package com.manekdm13.jarvis

import android.view.accessibility.AccessibilityNodeInfo
import android.widget.Button
import android.widget.FrameLayout
import android.view.ViewGroup
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAccessibilityTapResolverTest {
    @Test
    fun tapsOneExactVisibleNavigationControlInTheAttachedViewTree() {
        var clickCount = 0
        // Use the running activity window so AccessibilityNodeInfo actions reach real Views.
        val scenario = androidx.test.core.app.ActivityScenario.launch(MainActivity::class.java)
        try {
            scenario.onActivity { hostActivity ->
                val content = hostActivity.findViewById<ViewGroup>(android.R.id.content)
                val host = FrameLayout(hostActivity).apply {
                    setImportantForAccessibility(android.view.View.IMPORTANT_FOR_ACCESSIBILITY_YES)
                }
                val button = Button(hostActivity).apply {
                    text = "Search"
                    setOnClickListener { clickCount += 1 }
                }
                host.addView(button)
                content.addView(host, ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ))
                host.measure(
                    android.view.View.MeasureSpec.makeMeasureSpec(320, android.view.View.MeasureSpec.EXACTLY),
                    android.view.View.MeasureSpec.makeMeasureSpec(160, android.view.View.MeasureSpec.EXACTLY)
                )
                host.layout(0, 0, 320, 160)
                assertTrue("test button must be attached and laid out", button.isShown && button.width > 0 && button.height > 0)
                // Ask the attached View to create its accessibility snapshot after layout;
                // obtain(View) can produce an incomplete snapshot before the window traversal.
                val root = button.createAccessibilityNodeInfo()
                try {
                    assertEquals("SEARCH", root.text?.toString())
                    assertTrue("accessibility snapshot must be visible and clickable", root.isVisibleToUser && root.isClickable)
                    assertTrue(
                        JarvisAccessibilityTapResolver.performTap(root, "Search", { root.windowId }) {
                            button.performClick()
                        }
                    )
                    assertEquals(1, clickCount)
                } finally {
                    root.recycle()
                    content.removeView(host)
                }
            }
        } finally {
            scenario.close()
        }
    }

    @Test
    fun refusesTwoMatchingControlsInsteadOfGuessing() {
        var clickCount = 0
        val scenario = androidx.test.core.app.ActivityScenario.launch(MainActivity::class.java)
        try {
            scenario.onActivity { hostActivity ->
                val content = hostActivity.findViewById<ViewGroup>(android.R.id.content)
                val host = FrameLayout(hostActivity).apply {
                    setImportantForAccessibility(android.view.View.IMPORTANT_FOR_ACCESSIBILITY_YES)
                }
                repeat(2) {
                    host.addView(Button(hostActivity).apply {
                        text = "Search"
                        setOnClickListener { clickCount += 1 }
                    })
                }
                content.addView(host, ViewGroup.LayoutParams(
                    ViewGroup.LayoutParams.MATCH_PARENT,
                    ViewGroup.LayoutParams.WRAP_CONTENT
                ))
                val root = AccessibilityNodeInfo.obtain(host)
                try {
                    assertFalse(JarvisAccessibilityTapResolver.performTap(root, "Search", { root.windowId }))
                    assertEquals(0, clickCount)
                } finally {
                    root.recycle()
                    content.removeView(host)
                }
            }
        } finally {
            scenario.close()
        }
    }

    @Test
    fun rejectsWindowChangeBetweenResolutionAndAction() {
        var clickCount = 0
        val scenario = androidx.test.core.app.ActivityScenario.launch(MainActivity::class.java)
        try {
            scenario.onActivity { hostActivity ->
                val content = hostActivity.findViewById<ViewGroup>(android.R.id.content)
                val host = FrameLayout(hostActivity).apply {
                    setImportantForAccessibility(android.view.View.IMPORTANT_FOR_ACCESSIBILITY_YES)
                }
                val button = Button(hostActivity).apply {
                    text = "Search"
                    setOnClickListener { clickCount += 1 }
                }
                host.addView(button)
                content.addView(host)
                host.measure(
                    android.view.View.MeasureSpec.makeMeasureSpec(320, android.view.View.MeasureSpec.EXACTLY),
                    android.view.View.MeasureSpec.makeMeasureSpec(160, android.view.View.MeasureSpec.EXACTLY)
                )
                host.layout(0, 0, 320, 160)
                val root = button.createAccessibilityNodeInfo()
                try {
                    var observations = 0
                    val activeWindow = {
                        observations += 1
                        if (observations == 1) root.windowId else root.windowId + 1
                    }
                    assertFalse(
                        JarvisAccessibilityTapResolver.performTap(root, "Search", activeWindow) {
                            button.performClick()
                        }
                    )
                    assertEquals("Active window must be checked before and after target resolution", 2, observations)
                    assertEquals("A stale window must never receive the tap", 0, clickCount)
                } finally {
                    root.recycle()
                    content.removeView(host)
                }
            }
        } finally {
            scenario.close()
        }
    }

    @Test
    fun rejectsAStaleWindowBeforeAnyTap() {
        val scenario = androidx.test.core.app.ActivityScenario.launch(MainActivity::class.java)
        try {
            scenario.onActivity { hostActivity ->
                val host = FrameLayout(hostActivity).apply { setImportantForAccessibility(android.view.View.IMPORTANT_FOR_ACCESSIBILITY_YES) }
                host.addView(Button(hostActivity).apply { text = "Search" })
                val content = hostActivity.findViewById<ViewGroup>(android.R.id.content)
                content.addView(host)
                val root = AccessibilityNodeInfo.obtain(host)
                try {
                    assertFalse(JarvisAccessibilityTapResolver.performTap(root, "Search", { root.windowId + 1 }))
                } finally {
                    root.recycle()
                    content.removeView(host)
                }
            }
        } finally {
            scenario.close()
        }
    }
}
