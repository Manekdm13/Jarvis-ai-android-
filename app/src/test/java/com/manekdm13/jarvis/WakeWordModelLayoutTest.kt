package com.manekdm13.jarvis

import java.io.File
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.rules.TemporaryFolder

class WakeWordModelLayoutTest {
    private val temporary = TemporaryFolder()

    @Test
    fun reportsEveryMissingModelFileWithoutStartingCapture() {
        val layout = WakeWordModelLayout(File("missing-wake-model"))
        assertEquals(
            listOf(
                "encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                "decoder-epoch-12-avg-2-chunk-16-left-64.onnx",
                "joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx",
                "tokens.txt",
                "bpe.model",
                "keywords.txt"
            ),
            layout.missingFiles()
        )
    }

    @Test
    fun acceptsOnlyCompleteNonEmptyModelBundle() {
        val directory = createTempDir(prefix = "jarvis-kws-test")
        try {
            val layout = WakeWordModelLayout(directory)
            listOf(layout.encoder, layout.decoder, layout.joiner, layout.tokens, layout.bpeModel, layout.keywords)
                .forEach { it.writeText("test") }
            assertTrue(layout.missingFiles().isEmpty())
        } finally {
            directory.deleteRecursively()
        }
    }
}
