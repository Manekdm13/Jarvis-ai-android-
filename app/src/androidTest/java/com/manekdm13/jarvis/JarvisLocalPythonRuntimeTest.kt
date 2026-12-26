package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.util.concurrent.atomic.AtomicReference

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
    fun pythonBridgeRejectsExecutionOnAndroidMainThread() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val runtime = JarvisLocalPythonRuntime(context)
        val failure = AtomicReference<Throwable?>(null)

        InstrumentationRegistry.getInstrumentation().runOnMainSync {
            try {
                runtime.healthCheck()
            } catch (error: Throwable) {
                failure.set(error)
            }
        }

        assertTrue(failure.get() is IllegalStateException)
        assertTrue(failure.get()?.message.orEmpty().contains("main thread"))
    }

    @Test
    fun specialistToolRegistryExecutesLocalCalculationThroughEmbeddedPython() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val tools = JarvisSpecialistToolset(
            browserResearch = { _, _, _ -> error("Local calculation must not call browser research.") },
            localPythonRuntime = JarvisLocalPythonRuntime(context)
        )
        try {
            val result = tools.calculate("(12 * 12) + 1")
            assertTrue(result.error.orEmpty(), result.ok)
            assertEquals("145", result.output?.getString("value"))
            assertEquals("local.calculate", result.provenance?.toolId)
        } finally {
            tools.close()
        }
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
