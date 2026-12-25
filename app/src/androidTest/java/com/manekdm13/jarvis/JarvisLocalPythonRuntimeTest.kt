package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisLocalPythonRuntimeTest {
    @Test
    fun embeddedPythonStartsInsideTheAppAndReportsLocalHealth() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val runtime = JarvisLocalPythonRuntime(context)
        val result = runtime.healthCheck()

        assertEquals("ready", result.getString("status"))
        assertEquals("embedded-python", result.getString("engine"))
        assertFalse(result.getBoolean("network_required"))
        assertTrue(result.getString("python_version").startsWith("3.13."))
    }

    @Test
    fun localPythonCalculatorRunsWithoutNetworkAndReturnsBoundedResult() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val runtime = JarvisLocalPythonRuntime(context)
        val result = runtime.calculate("(20 + 22) * 3")

        assertEquals("126", result.getString("value"))
        assertEquals("integer", result.getString("result_type"))
        assertEquals("embedded-python", result.getString("engine"))
    }
}
