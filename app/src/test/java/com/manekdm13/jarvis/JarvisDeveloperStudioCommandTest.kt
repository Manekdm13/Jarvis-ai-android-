package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class JarvisDeveloperStudioCommandTest {
    @Test
    fun parsesExplicitWebsiteCreationWithJarvisPrefix() {
        val request = JarvisDeveloperStudioCommand.parse(
            "Jarvis, build me a website for my food science portfolio"
        )
        assertEquals("my food science portfolio", request?.projectName)
        assertEquals("Jarvis, build me a website for my food science portfolio", request?.brief)
    }

    @Test
    fun parsesDirectImperativeWithoutPrefix() {
        val request = JarvisDeveloperStudioCommand.parse("Create a landing page for my bakery")
        assertEquals("my bakery", request?.projectName)
    }

    @Test
    fun rejectsQuestionsTutorialsAndNonWebsiteRequests() {
        assertNull(JarvisDeveloperStudioCommand.parse("Can you build a website for my bakery?"))
        assertNull(JarvisDeveloperStudioCommand.parse("How do I create a website?"))
        assertNull(JarvisDeveloperStudioCommand.parse("Build me an Android app"))
        assertNull(JarvisDeveloperStudioCommand.parse("Explain how websites work"))
    }

    @Test
    fun rejectsDeploymentAndPublishingRequests() {
        assertNull(JarvisDeveloperStudioCommand.parse("Build a website for my bakery and deploy it"))
        assertNull(JarvisDeveloperStudioCommand.parse("Create a portfolio site and publish it"))
    }

    @Test
    fun rejectsEmptyAndOversizedRequests() {
        assertNull(JarvisDeveloperStudioCommand.parse("   "))
        assertNull(JarvisDeveloperStudioCommand.parse("Create a website " + "x".repeat(4_001)))
    }
}
