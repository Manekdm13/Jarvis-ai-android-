package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class WakeWordModelInstallerTest {
    @Test
    fun acceptsOnlyRequiredFilesAtTheExpectedArchiveRoot() {
        assertEquals(
            "tokens.txt",
            WakeWordModelInstaller.safeModelEntryName(
                "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/tokens.txt"
            )
        )
    }

    @Test
    fun rejectsPathTraversalAndUnexpectedArchiveRoots() {
        assertNull(
            WakeWordModelInstaller.safeModelEntryName(
                "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/../outside.txt"
            )
        )
        assertNull(
            WakeWordModelInstaller.safeModelEntryName(
                "other-model/tokens.txt"
            )
        )
        assertNull(
            WakeWordModelInstaller.safeModelEntryName(
                "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/test_wavs/sample.wav"
            )
        )
    }
}
