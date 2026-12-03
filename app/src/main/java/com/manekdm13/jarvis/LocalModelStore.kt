package com.manekdm13.jarvis

import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.nio.file.AtomicMoveNotSupportedException
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/**
 * A model artifact is accepted only when its source, filename, size ceiling and digest
 * are explicitly pinned by the application. Model binaries are never bundled in Git.
 */
internal data class LocalModelArtifact(
    val downloadUrl: String,
    val fileName: String,
    val sha256: String,
    val maxBytes: Long,
    val expectedBytes: Long? = null
) {
    init {
        require(URI(downloadUrl).scheme.equals("https", ignoreCase = true)) {
            "Local model downloads must use HTTPS."
        }
        require(fileName.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]*\\.gguf"))) {
            "Model filename must be a simple GGUF filename."
        }
        require(sha256.matches(Regex("[a-fA-F0-9]{64}"))) {
            "A pinned SHA-256 digest is required before downloading a model."
        }
        require(maxBytes in 1..MAX_MODEL_BYTES) { "Model size ceiling is outside the supported range." }
        require(expectedBytes == null || expectedBytes in 1..maxBytes) {
            "Expected model size must fit within the configured size ceiling."
        }
    }

    companion object {
        const val MAX_MODEL_BYTES = 4L * 1024L * 1024L * 1024L
    }
}

/**
 * Downloads a pinned GGUF into app-private storage. The final filename becomes visible
 * only after the complete file passes size and SHA-256 verification.
 */
internal class LocalModelStore(private val privateModelDirectory: File) {
    suspend fun install(
        artifact: LocalModelArtifact,
        onProgress: (downloadedBytes: Long, totalBytes: Long?) -> Unit = { _, _ -> }
    ): File = withContext(Dispatchers.IO) {
        if (!privateModelDirectory.exists() && !privateModelDirectory.mkdirs()) {
            throw IOException("Could not create private model directory.")
        }
        if (!privateModelDirectory.isDirectory) throw IOException("Model storage path is not a directory.")

        val destination = File(privateModelDirectory, artifact.fileName)
        if (destination.exists()) {
            if (sha256(destination) == artifact.sha256.lowercase()) return@withContext destination
            throw IOException("A model file with this name already exists but failed SHA-256 verification. Remove it before retrying.")
        }

        val temporary = File(privateModelDirectory, "${artifact.fileName}.part")
        if (temporary.exists() && !temporary.delete()) {
            throw IOException("Could not clear an interrupted model download.")
        }

        var connection: HttpURLConnection? = null
        var installed = false
        try {
            val opened = URL(artifact.downloadUrl).openConnection() as? HttpURLConnection
                ?: throw IOException("Unsupported model download connection.")
            connection = opened
            opened.connectTimeout = 20_000
            opened.readTimeout = 30_000
            opened.instanceFollowRedirects = true
            opened.requestMethod = "GET"
            opened.setRequestProperty("User-Agent", "JARVIS-Android-OfflineModel/1")
            opened.connect()

            if (!opened.url.protocol.equals("https", ignoreCase = true)) {
                throw IOException("Model download redirected to a non-HTTPS URL.")
            }
            val status = opened.responseCode
            if (status != HttpURLConnection.HTTP_OK) {
                throw IOException("Model download failed with HTTP $status.")
            }
            val contentLength = opened.contentLengthLong.takeIf { it >= 0L }
            if (contentLength != null && contentLength > artifact.maxBytes) {
                throw IOException("Model download exceeds the configured size ceiling.")
            }
            if (artifact.expectedBytes != null && contentLength != null && contentLength != artifact.expectedBytes) {
                throw IOException("Model download size does not match the pinned artifact metadata.")
            }

            val digest = MessageDigest.getInstance("SHA-256")
            var downloaded = 0L
            opened.inputStream.use { input ->
                temporary.outputStream().buffered().use { output ->
                    val buffer = ByteArray(DEFAULT_BUFFER_SIZE * 16)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloaded += count
                        if (downloaded > artifact.maxBytes) {
                            throw IOException("Model download exceeded the configured size ceiling.")
                        }
                        output.write(buffer, 0, count)
                        digest.update(buffer, 0, count)
                        onProgress(downloaded, contentLength)
                    }
                }
            }

            if (artifact.expectedBytes != null && downloaded != artifact.expectedBytes) {
                throw IOException("Downloaded model size does not match the pinned artifact metadata.")
            }
            val actualDigest = digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
            if (!actualDigest.equals(artifact.sha256, ignoreCase = true)) {
                throw IOException("Model SHA-256 verification failed; the downloaded file was rejected.")
            }

            try {
                Files.move(temporary.toPath(), destination.toPath(), StandardCopyOption.ATOMIC_MOVE)
            } catch (_: AtomicMoveNotSupportedException) {
                Files.move(temporary.toPath(), destination.toPath())
            }
            installed = true
            destination
        } finally {
            connection?.disconnect()
            if (!installed && temporary.exists()) temporary.delete()
        }
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE * 16)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }
}
