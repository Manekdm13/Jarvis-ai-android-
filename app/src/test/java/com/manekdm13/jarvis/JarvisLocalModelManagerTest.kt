package com.manekdm13.jarvis

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Test

class JarvisLocalModelManagerTest {
    @Test
    fun sha256UsesUnsignedBytesAndMatchesKnownDigest() {
        val file = File.createTempFile("jarvis-model-check", ".txt")
        try {
            file.writeText("abc")
            assertEquals(
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                JarvisLocalModelManager.sha256(file)
            )

            file.writeText("abd")
            assertNotEquals(
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                JarvisLocalModelManager.sha256(file)
            )
        } finally {
            file.delete()
        }
    }
}
