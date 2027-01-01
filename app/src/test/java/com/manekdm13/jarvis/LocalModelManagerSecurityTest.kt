package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.net.URI

class LocalModelManagerSecurityTest {
    @Test fun acceptsOnlyPinnedModelDeliveryHosts() {
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("huggingface.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs.huggingface.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cas-bridge.xethub.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cas-server.xethub.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cas-server.xethub-eu.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("transfer.xethub.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("transfer.xethub-eu.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("us.aws.cdn.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("us.gcp.cdn.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs-us-1.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs-eu-1.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs.hf.co"))
        assertTrue(LocalModelSecurity.isAllowedRedirectHost("cdn-lfs.huggingface.co"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("user-content.huggingface.co"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("attacker.cdn-lfs.huggingface.co"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("anything.xethub.hf.co"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("huggingface.co.")) 
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("huggingface.co.attacker.example"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("attacker.example"))
        assertFalse(LocalModelSecurity.isAllowedRedirectHost("xethub.hf.co.attacker.example"))
    }

    @Test fun rejectsUnsafeRedirectSchemesCredentialsPortsAndHosts() {
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co/model")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://cas-bridge.xethub.hf.co/file?token=opaque")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://transfer.xethub.hf.co/file?token=opaque")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://us.aws.cdn.hf.co/file?token=opaque")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://cdn-lfs-us-1.hf.co/file?token=opaque")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("http://huggingface.co/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://user@huggingface.co/model")))
        assertTrue(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co:443/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co:8443/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://huggingface.co.attacker.example/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://user-content.huggingface.co/model")))
        assertFalse(LocalModelSecurity.isAllowedRedirectUri(URI("https://anything.xethub.hf.co/model")))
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

    @Test fun atomicPromotionReplacesOnlyAfterACompleteTemporaryArtifactExists() {
        val directory = Files.createTempDirectory("jarvis-model-promotion-").toFile()
        val temporary = File(directory, "model.part")
        val destination = File(directory, "model.litertlm")
        try {
            temporary.writeText("verified-new-model")
            destination.writeText("previous-model")

            LocalModelSecurity.promoteAtomically(temporary, destination)

            assertEquals("verified-new-model", destination.readText())
            assertFalse("Temporary artifact must be removed after promotion", temporary.exists())
        } finally {
            directory.deleteRecursively()
        }
    }

    @Test fun atomicPromotionRejectsFilesOutsideThePrivateModelDirectory() {
        val sourceDirectory = Files.createTempDirectory("jarvis-model-source-").toFile()
        val destinationDirectory = Files.createTempDirectory("jarvis-model-destination-").toFile()
        val temporary = File(sourceDirectory, "model.part")
        val destination = File(destinationDirectory, "model.litertlm")
        try {
            temporary.writeText("verified-model")
            destination.writeText("previous-model")

            val error = runCatching {
                LocalModelSecurity.promoteAtomically(temporary, destination)
            }.exceptionOrNull()

            assertTrue(error is IllegalArgumentException)
            assertEquals("previous-model", destination.readText())
            assertEquals("verified-model", temporary.readText())
        } finally {
            sourceDirectory.deleteRecursively()
            destinationDirectory.deleteRecursively()
        }
    }

    @Test fun modelArtifactIsPinnedToImmutableRevisionAndExpectedDigest() {
        assertEquals(343_490_560L, LocalModelManager.MODEL_SIZE_BYTES)
        assertEquals(
            "bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0",
            LocalModelManager.MODEL_SHA256
        )
        assertEquals(
            "8d42ab5f1db14cad987fac57aeb17d070f9e180d",
            LocalModelManager.MODEL_REVISION
        )
        assertTrue(LocalModelManager.MODEL_URL.contains(LocalModelManager.MODEL_REVISION))
        assertTrue(LocalModelManager.MODEL_URL.startsWith("https://huggingface.co/"))
    }
}
