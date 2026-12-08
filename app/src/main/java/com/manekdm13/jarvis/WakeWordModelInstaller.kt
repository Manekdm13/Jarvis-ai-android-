package com.manekdm13.jarvis

import android.content.Context
import java.io.BufferedInputStream
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import org.apache.commons.compress.compressors.bzip2.BZip2CompressorInputStream
import org.apache.commons.compress.archivers.tar.TarArchiveInputStream

/**
 * User-invoked installer for the official English sherpa-onnx KWS bundle.
 *
 * The model is downloaded from its upstream HTTPS release, checksum-verified
 * before extraction, and installed only in app-private storage. No model binary
 * is redistributed in the APK or repository.
 */
internal class WakeWordModelInstaller(context: Context) {
    private val filesDir = context.applicationContext.filesDir

    @Throws(IOException::class)
    fun install(onProgress: (downloaded: Long, total: Long) -> Unit = { _, _ -> }) {
        val archive = File(filesDir, ARCHIVE_NAME + ".download")
        val staging = File(filesDir, MODEL_DIRECTORY + ".staging")
        val target = File(filesDir, MODEL_DIRECTORY)
        val backup = File(filesDir, MODEL_DIRECTORY + ".backup")

        archive.delete()
        staging.deleteRecursively()
        backup.deleteRecursively()

        try {
            downloadArchive(archive, onProgress)
            val actualDigest = sha256(archive)
            if (!actualDigest.equals(ARCHIVE_SHA256, ignoreCase = true)) {
                throw IOException("Wake-word model checksum verification failed.")
            }

            if (!staging.mkdirs() && !staging.isDirectory) {
                throw IOException("Could not create the private model staging directory.")
            }
            extractModel(archive, staging)
            val missing = WakeWordModelLayout(staging).missingFiles()
            if (missing.isNotEmpty()) {
                throw IOException("The model archive is incomplete: " + missing.joinToString())
            }

            if (target.exists() && !target.renameTo(backup)) {
                throw IOException("Could not safely replace the previous wake-word model.")
            }
            if (!staging.renameTo(target)) {
                if (backup.exists()) backup.renameTo(target)
                throw IOException("Could not atomically install the wake-word model.")
            }
            backup.deleteRecursively()
        } finally {
            archive.delete()
            staging.deleteRecursively()
            // Keep a backup only if rollback itself failed; never erase the only
            // surviving valid model after a failed replacement.
            if (target.isDirectory) backup.deleteRecursively()
        }
    }

    @Throws(IOException::class)
    private fun downloadArchive(
        destination: File,
        onProgress: (downloaded: Long, total: Long) -> Unit
    ) {
        val connection = (URL(ARCHIVE_URL).openConnection() as HttpURLConnection).apply {
            connectTimeout = CONNECT_TIMEOUT_MS
            readTimeout = READ_TIMEOUT_MS
            instanceFollowRedirects = true
            requestMethod = "GET"
            setRequestProperty("User-Agent", "JARVIS-Android-WakeWord/1")
            setRequestProperty("Accept", "application/octet-stream")
        }
        try {
            val status = connection.responseCode
            if (status != HttpURLConnection.HTTP_OK) {
                throw IOException("Wake-word model download failed (HTTP $status).")
            }
            if (connection.url.protocol != "https") {
                throw IOException("Wake-word model download left the secure HTTPS connection.")
            }
            val total = connection.contentLengthLong
            if (total != EXPECTED_ARCHIVE_BYTES) {
                throw IOException("Unexpected wake-word model archive size.")
            }
            var downloaded = 0L
            connection.inputStream.use { input ->
                FileOutputStream(destination).use { output ->
                    val buffer = ByteArray(COPY_BUFFER_BYTES)
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloaded += count
                        if (downloaded > EXPECTED_ARCHIVE_BYTES) {
                            throw IOException("Wake-word model archive exceeded its expected size.")
                        }
                        output.write(buffer, 0, count)
                        onProgress(downloaded, total)
                    }
                    output.fd.sync()
                }
            }
            if (downloaded != EXPECTED_ARCHIVE_BYTES) {
                throw IOException("Wake-word model download was incomplete.")
            }
        } finally {
            connection.disconnect()
        }
    }

    @Throws(IOException::class)
    private fun extractModel(archive: File, destination: File) {
        val found = mutableSetOf<String>()
        FileInputStream(archive).use { fileInput ->
            BufferedInputStream(fileInput).use { buffered ->
                BZip2CompressorInputStream(buffered).use { bzip ->
                    TarArchiveInputStream(bzip).use { tar ->
                        while (true) {
                            val entry = tar.nextTarEntry ?: break
                            if (entry.isSymbolicLink || entry.isLink || entry.isCharacterDevice ||
                                entry.isBlockDevice || entry.isFIFO
                            ) {
                                throw IOException("The model archive contains an unsupported link or special file.")
                            }
                            if (entry.isDirectory) continue
                            val relativeName = safeModelEntryName(entry.name) ?: continue
                            val limit = FILE_SIZE_LIMITS[relativeName] ?: continue
                            if (entry.size <= 0L || entry.size > limit) {
                                throw IOException("Invalid size for wake-word model file: $relativeName")
                            }
                            if (!found.add(relativeName)) {
                                throw IOException("Duplicate wake-word model file: $relativeName")
                            }
                            val outputFile = File(destination, relativeName)
                            FileOutputStream(outputFile).use { output ->
                                val buffer = ByteArray(COPY_BUFFER_BYTES)
                                var copied = 0L
                                while (true) {
                                    val count = tar.read(buffer)
                                    if (count < 0) break
                                    copied += count
                                    if (copied > entry.size || copied > limit) {
                                        throw IOException("Wake-word model entry exceeded its declared size.")
                                    }
                                    output.write(buffer, 0, count)
                                }
                                if (copied != entry.size) {
                                    throw IOException("Truncated wake-word model entry: $relativeName")
                                }
                                output.fd.sync()
                            }
                        }
                    }
                }
            }
        }
        val required = FILE_SIZE_LIMITS.keys
        if (!found.containsAll(required)) {
            throw IOException("The archive did not contain every required wake-word model file.")
        }
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        FileInputStream(file).use { input ->
            val buffer = ByteArray(COPY_BUFFER_BYTES)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    companion object {
        const val MODEL_DIRECTORY = "wakeword-model"
        private const val MODEL_ARCHIVE_ROOT = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01/"
        private const val ARCHIVE_NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2"
        private const val ARCHIVE_URL =
            "https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/$ARCHIVE_NAME"
        private const val ARCHIVE_SHA256 =
            "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
        private const val EXPECTED_ARCHIVE_BYTES = 17_626_723L
        private const val CONNECT_TIMEOUT_MS = 20_000
        private const val READ_TIMEOUT_MS = 60_000
        private const val COPY_BUFFER_BYTES = 32 * 1024

        private val FILE_SIZE_LIMITS = linkedMapOf(
            "encoder-epoch-12-avg-2-chunk-16-left-64.onnx" to 20L * 1024 * 1024,
            "decoder-epoch-12-avg-2-chunk-16-left-64.onnx" to 3L * 1024 * 1024,
            "joiner-epoch-12-avg-2-chunk-16-left-64.onnx" to 2L * 1024 * 1024,
            "tokens.txt" to 128L * 1024,
            "bpe.model" to 1L * 1024 * 1024,
            "keywords.txt" to 16L * 1024
        )

        internal fun safeModelEntryName(entryName: String): String? {
            if (!entryName.startsWith(MODEL_ARCHIVE_ROOT)) return null
            val relative = entryName.removePrefix(MODEL_ARCHIVE_ROOT)
            if (relative.isBlank() || relative.contains('/') || relative.contains('\\') ||
                relative == "." || relative == ".." || relative.contains("..")
            ) return null
            return relative.takeIf { it in FILE_SIZE_LIMITS }
        }
    }
}
