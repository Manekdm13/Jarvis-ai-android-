package com.manekdm13.jarvis

import android.content.Context
import android.os.StatFs
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.Dispatchers
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.Locale

/**
 * Installs one reviewed LiteRT-LM artifact into private app storage.
 * The size and SHA-256 are pinned, so a changing upstream URL cannot silently
 * replace the approved model payload.
 */
internal object JarvisLocalModelManager {
    const val MODEL_ID = "qwen3-1.7b-int8-litertlm"
    const val MODEL_DISPLAY_NAME = "Qwen3 1.7B (INT8)"
    const val EXPECTED_BYTES = 1_754_890_240L
    private const val HTTP_RANGE_NOT_SATISFIABLE = 416
    const val MODEL_SIZE_LABEL = "1.63 GiB"
    private const val EXPECTED_SHA256 = "e40599625f3e446d6522674586a40566d6a3a117af608f6e9ea46ac86d326461"
    private const val DOWNLOAD_URL =
        "https://huggingface.co/litert-community/Qwen3-1.7B/resolve/ebb4eef4c07c0ecf019fa3cf7b501771d44ca21f/Qwen3_1.7B.litertlm?download=true"
    private const val CONNECT_TIMEOUT_MS = 20_000
    private const val READ_TIMEOUT_MS = 45_000
    private const val MIN_FREE_BYTES_AFTER_DOWNLOAD = 256L * 1024L * 1024L
    private const val PROGRESS_INTERVAL_BYTES = 4L * 1024L * 1024L

    data class Progress(val downloadedBytes: Long, val totalBytes: Long) {
        val fraction: Float
            get() = (downloadedBytes.toFloat() / totalBytes.toFloat()).coerceIn(0f, 1f)
    }

    /** Start the model-download socket only while Online/Auto mode is still committed. */
    internal fun connectForDownload(context: Context, connection: HttpURLConnection) {
        JarvisAiModePreferences.withNetworkAllowed(context, "Local model download") {
            connection.connect()
        }
    }

    fun modelFile(context: Context): File =
        File(File(context.applicationContext.filesDir, "models"), "qwen3-1.7b-int8.litertlm")

    fun isInstalled(context: Context): Boolean {
        val file = modelFile(context)
        return file.isFile && file.length() == EXPECTED_BYTES
    }

    suspend fun verifyInstalled(context: Context): File = withContext(Dispatchers.IO) {
        val file = modelFile(context)
        check(file.isFile && file.length() == EXPECTED_BYTES) {
            "The local model is not installed or has an unexpected size."
        }
        check(sha256(file) == EXPECTED_SHA256) {
            "The installed model failed its SHA-256 integrity check. Re-download it from JARVIS Settings."
        }
        file
    }

    suspend fun download(
        context: Context,
        onProgress: (Progress) -> Unit = {}
    ): File = withContext(Dispatchers.IO) {
        val appContext = context.applicationContext
        val destination = modelFile(appContext)
        val directory = destination.parentFile ?: error("Model storage directory is unavailable.")
        check(directory.mkdirs() || directory.isDirectory) { "Could not create the private model directory." }

        val partial = File(directory, destination.name + ".part")
        if (destination.isFile && destination.length() == EXPECTED_BYTES &&
            runCatching { sha256(destination) == EXPECTED_SHA256 }.getOrDefault(false)
        ) {
            // Reuse a verified installation, but never leave an old interrupted
            // update consuming a second model-sized file in private storage.
            if (partial.exists()) {
                check(partial.delete()) { "Could not remove a stale partial model download." }
            }
            onProgress(Progress(EXPECTED_BYTES, EXPECTED_BYTES))
            return@withContext destination
        }

        var downloadedBytes = if (partial.isFile) partial.length() else 0L
        if (downloadedBytes > EXPECTED_BYTES) {
            check(partial.delete()) { "Could not clear an oversized partial model download." }
            downloadedBytes = 0L
        }

        // A fully downloaded partial may only need final verification and installation.
        if (downloadedBytes == EXPECTED_BYTES) {
            if (runCatching { sha256(partial) == EXPECTED_SHA256 }.getOrDefault(false)) {
                installVerifiedPartial(partial, destination)
                onProgress(Progress(EXPECTED_BYTES, EXPECTED_BYTES))
                return@withContext destination
            }
            check(partial.delete()) { "A corrupt completed partial model could not be removed." }
            downloadedBytes = 0L
        }

        val remainingBytes = EXPECTED_BYTES - downloadedBytes
        val available = StatFs(appContext.filesDir.absolutePath).availableBytes
        val requiredBytes = remainingBytes + MIN_FREE_BYTES_AFTER_DOWNLOAD
        check(available >= requiredBytes) {
            "Not enough internal storage to continue the model download. JARVIS needs at least ${requiredBytes / (1024 * 1024)} MiB free."
        }

        val digest = MessageDigest.getInstance("SHA-256")
        if (downloadedBytes > 0L) {
            // Re-hash the existing partial so the final checksum covers every byte.
            partial.inputStream().buffered().use { input ->
                val buffer = ByteArray(128 * 1024)
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val count = input.read(buffer)
                    if (count < 0) break
                    digest.update(buffer, 0, count)
                }
            }
        }

        var connection: HttpURLConnection? = null
        try {
            connection = (URL(DOWNLOAD_URL).openConnection() as HttpURLConnection).apply {
                connectTimeout = CONNECT_TIMEOUT_MS
                readTimeout = READ_TIMEOUT_MS
                requestMethod = "GET"
                instanceFollowRedirects = true
                useCaches = false
                setRequestProperty("Accept", "application/octet-stream")
                setRequestProperty("Accept-Encoding", "identity")
                setRequestProperty("User-Agent", "JARVIS-Android/LocalModelManager")
                if (downloadedBytes > 0L) {
                    setRequestProperty("Range", "bytes=$downloadedBytes-")
                }
            }
            connectForDownload(appContext, connection)
            val responseCode = connection.responseCode

            if (downloadedBytes > 0L && responseCode == HTTP_RANGE_NOT_SATISFIABLE) {
                check(partial.delete() || !partial.exists()) {
                    "The server rejected the resume range and the partial file could not be removed."
                }
                error("The server rejected the saved byte range. The partial download was discarded; retry to start again.")
            } else if (downloadedBytes > 0L && responseCode == HttpURLConnection.HTTP_OK) {
                // The server ignored Range. Restart from its full response, never append it.
                if (partial.exists()) {
                    check(partial.delete()) { "Could not restart a partial model download safely." }
                }
                downloadedBytes = 0L
                digest.reset()
            } else if (downloadedBytes > 0L && responseCode == HttpURLConnection.HTTP_PARTIAL) {
                val expectedRange = "bytes $downloadedBytes-${EXPECTED_BYTES - 1}/$EXPECTED_BYTES"
                if (connection.getHeaderField("Content-Range") != expectedRange) {
                    check(partial.delete() || !partial.exists()) {
                        "The server returned an invalid byte range and the partial file could not be removed."
                    }
                    error("The model server returned an unexpected byte range. The partial download was discarded; retry to start again.")
                }
            } else {
                check(responseCode == HttpURLConnection.HTTP_OK) {
                    "Model download failed with HTTP $responseCode."
                }
            }

            val expectedResponseBytes = EXPECTED_BYTES - downloadedBytes
            val declaredLength = connection.contentLengthLong
            if (declaredLength != -1L && declaredLength != expectedResponseBytes) {
                partial.delete()
                error("The model server returned an unexpected response length. The partial download was discarded.")
            }

            onProgress(Progress(downloadedBytes, EXPECTED_BYTES))
            var lastReported = downloadedBytes
            FileOutputStream(partial, downloadedBytes > 0L).use { output ->
                connection.inputStream.use { input ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        JarvisAiModePreferences.requireNetworkAllowed(appContext, "Local model download")
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloadedBytes += count
                        check(downloadedBytes <= EXPECTED_BYTES) {
                            "The downloaded model is larger than expected."
                        }
                        digest.update(buffer, 0, count)
                        output.write(buffer, 0, count)
                        if (downloadedBytes - lastReported >= PROGRESS_INTERVAL_BYTES) {
                            onProgress(Progress(downloadedBytes, EXPECTED_BYTES))
                            lastReported = downloadedBytes
                        }
                    }
                }
                output.fd.sync()
            }

            check(downloadedBytes == EXPECTED_BYTES) {
                "The model download was incomplete ($downloadedBytes of $EXPECTED_BYTES bytes)."
            }
            val actualSha = digest.digest().joinToString("") { "%02x".format(Locale.ROOT, it.toInt() and 0xff) }
            if (actualSha != EXPECTED_SHA256) {
                partial.delete()
                error("The downloaded model failed its SHA-256 integrity check. The file was rejected.")
            }

            installVerifiedPartial(partial, destination)
            onProgress(Progress(EXPECTED_BYTES, EXPECTED_BYTES))
            destination
        } catch (error: Throwable) {
            // Keep a bounded partial for a later Range request after a transient
            // network failure or user cancellation. It is never loaded directly:
            // the entire file must pass the pinned SHA-256 before installation.
            if (partial.exists() && partial.length() > EXPECTED_BYTES) {
                partial.delete()
            }
            throw error
        } finally {
            connection?.disconnect()
        }
    }

    private fun installVerifiedPartial(partial: File, destination: File) {
        try {
            Files.move(
                partial.toPath(),
                destination.toPath(),
                StandardCopyOption.ATOMIC_MOVE,
                StandardCopyOption.REPLACE_EXISTING
            )
        } catch (_: java.nio.file.AtomicMoveNotSupportedException) {
            check(partial.renameTo(destination)) { "Could not atomically install the verified model." }
        }
    }

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(128 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(Locale.ROOT, it.toInt() and 0xff) }
    }
}
