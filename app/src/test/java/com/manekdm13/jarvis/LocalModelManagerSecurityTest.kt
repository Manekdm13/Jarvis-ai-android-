package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.net.URI

class LocalModelManagerSecurityTest {
    @Test fun acceptsOnlyPinnedModelDeliveryHosts() {
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("huggingface.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs.huggingface.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cas-bridge.xethub.hf.co"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("huggingface.co.attacker.example"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("attacker.example"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("xethub.hf.co.attacker.example"))
    }

    @Test fun rejectsUnsafeRedirectSchemesCredentialsPortsAndHosts() {
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co/model")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://cas-bridge.xethub.hf.co/file?token=opaque")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("http://huggingface.co/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://user@huggingface.co/model")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co:443/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co:8443/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co.attacker.example/model")))
    }

    @Test fun verifiesStreamingSha256() {
        val file = File.createTempFile("jarvis-model-integrity", ".bin")
        try {
            file.writeText("abc")
            assertEquals(
                "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad",
                LocalModelSecurity.sha256(file)
            )
        } finally {
            file.delete()
        }
    }

    @Test fun modelArtifactIsPinnedToImmutableRevisionAndExpectedDigest() {
        assertEquals(344_686_592L, LocalModelManager.MODEL_SIZE_BYTES)
        assertEquals(
            "96491bb0f78fa68098bf8f1d3628194c97041aff7894f8cc29303b3acdb877a9",
            LocalModelManager.MODEL_SHA256
        )
        assertEquals(
            "e6bb3e4a1eb3f663153f0c1c12b735d64be657a7",
            LocalModelManager.MODEL_REVISION
        )
        assertTrue(LocalModelManager.MODEL_URL.contains(LocalModelManager.MODEL_REVISION))
        assertTrue(LocalModelManager.MODEL_URL.startsWith("https://huggingface.co/"))
    }
}
