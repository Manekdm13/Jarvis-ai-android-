package com.manekdm13.jarvis

import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSectionContractTest {
    @Test
    fun allTwentyOneSectionsHaveUniqueInstructionsAndStarterActions() {
        val sections = JarvisSections.all

        assertEquals("The JARVIS hub must expose exactly 21 sections", 21, sections.size)
        assertEquals("Every section ID must be unique", 21, sections.map { it.id }.distinct().size)
        assertEquals(
            "Every section must have its own server-owned specialist instruction",
            21,
            sections.map { JarvisSections.systemInstruction(it.id) }.distinct().size
        )

        sections.forEach { section ->
            assertTrue("Missing section name for ${section.id}", section.name.isNotBlank())
            assertTrue("Missing description for ${section.id}", section.description.isNotBlank())
            assertTrue(
                "Section ${section.id} must expose at least three starter actions",
                JarvisSections.actions(section.id).size >= 3
            )
            assertTrue(
                "Section ${section.id} must have a meaningful specialist instruction",
                JarvisSections.systemInstruction(section.id).length > 80
            )
        }

        assertEquals(7, sections.count { it.status == SectionStatus.FOUNDATION })
        assertEquals(14, sections.count { it.status == SectionStatus.AI_WORKSPACE })
    }

    @Test
    fun releasePackageIdentityMatchesTheOriginalJarvisInstall() {
        val packageName = InstrumentationRegistry.getInstrumentation().targetContext.packageName
        assertEquals("com.manekdm13.jarvis", packageName)
    }
}
