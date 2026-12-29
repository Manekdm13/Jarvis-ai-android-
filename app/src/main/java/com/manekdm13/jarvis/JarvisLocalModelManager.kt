package com.manekdm13.jarvis

import android.content.Context
import android.os.StatFs
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.InternalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.job
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.ConcurrentHashMap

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
    internal const val MODEL_DOWNLOAD_HOST = "huggingface.co"
    internal const val MODEL_DOWNLOAD_PATH =
        "/litert-community/Qwen3-1.7B/resolve/ebb4eef4c07c0ecf019fa3cf7b501771d44ca21f/Qwen3_1.7B.litertlm"
    internal const val MAX_DOWNLOAD_REDIRECTS = 5
    private val MODEL_DOWNLOAD_CDN_HOSTS = setOf(
        "cas-server.xethub.hf.co",
        "cas-server.xethub-eu.hf.co",
        "transfer.xethub.hf.co",
        "transfer.xethub-eu.hf.co",
        "us.aws.cdn.hf.co",
        "us.gcp.cdn.hf.co",
        "cdn-lfs-us-1.hf.co",
        "cdn-lfs-eu-1.hf.co"
    )
    private val REDIRECT_STATUS_CODES = setOf(
        HttpURLConnection.HTTP_MOVED_PERM,
        HttpURLConnection.HTTP_MOVED_TEMP,
        HttpURLConnection.HTTP_SEE_OTHER,
        307,
        308
    )
    private const val DOWNLOAD_URL =
        "https://$MODEL_DOWNLOAD_HOST$MODEL_DOWNLOAD_PATH?download=true"
    private const val CONNECT_TIMEOUT_MS = 20_000
    private const val READ_TIMEOUT_MS = 45_000
    private const val MIN_FREE_BYTES_AFTER_DOWNLOAD = 256L * 1024L * 1024L
    private const val PROGRESS_INTERVAL_BYTES = 4L * 1024L * 1024L

    data class Progress(val downloadedBytes: Long, val totalBytes: Long) {
        val fraction: Float
            get() = (downloadedBytes.toFloat() / totalBytes.toFloat()).coerceIn(0f, 1f)
    }

    /**
     * The sole owner-started Offline-only network exception lives inside this
     * downloader. Do not expose a general-purpose bypass through the shared
     * network policy: every URL is validated by openModelDownloadResponse()
     * before this private helper opens its socket. Final bytes remain untrusted
     * until the pinned size and SHA-256 pass before installation.
     */
    internal fun connectOwnerInitiatedModelDownload(connection: HttpURLConnection) {
        require(isAllowedModelDownloadUrl(connection.url)) {
            "The model download URL is not an approved HTTPS Hugging Face artifact/CDN URL."
        }
        connection.connect()
    }

    /**
     * Hugging Face serves model bytes from a documented, separate CDN/Xet host set.
     * Disable HttpURLConnection's automatic redirects so every HTTPS hop is checked
     * before its socket is opened. Never forward Authorization/Cookie headers.
     */
    private fun isPinnedModelDownloadUrl(url: URL): Boolean =
        url.protocol.equals("https", ignoreCase = true) &&
            url.port in listOf(-1, 443) &&
            url.userInfo.isNullOrEmpty() &&
            url.ref.isNullOrEmpty() &&
            url.host.equals(MODEL_DOWNLOAD_HOST, ignoreCase = true) &&
            url.path == MODEL_DOWNLOAD_PATH &&
            url.query == "download=true"

    internal fun isAllowedModelDownloadUrl(url: URL): Boolean {
        if (!url.protocol.equals("https", ignoreCase = true) ||
            url.port !in listOf(-1, 443) ||
            !url.userInfo.isNullOrEmpty() ||
            !url.ref.isNullOrEmpty()
        ) {
            return false
        }

        val host = url.host.lowercase(Locale.ROOT)
        return isPinnedModelDownloadUrl(url) || host in MODEL_DOWNLOAD_CDN_HOSTS
    }

    private fun newDownloadConnection(
        url: URL,
        downloadedBytes: Long,
        connectionFactory: (URL) -> HttpURLConnection
    ): HttpURLConnection {
        return connectionFactory(url).apply {
            connectTimeout = CONNECT_TIMEOUT_MS
            readTimeout = READ_TIMEOUT_MS
            requestMethod = "GET"
            instanceFollowRedirects = false
            useCaches = false
            setRequestProperty("Accept", "application/octet-stream")
            setRequestProperty("Accept-Encoding", "identity")
            setRequestProperty("User-Agent", "JARVIS-Android/LocalModelManager")
            if (downloadedBytes > 0L) {
                setRequestProperty("Range", "bytes=$downloadedBytes-")
            }
        }
    }

    private fun openModelDownloadResponse(
        initialUrl: URL,
        downloadedBytes: Long,
        activeConnections: MutableSet<HttpURLConnection>,
        downloadJob: Job,
        connectionFactory: (URL) -> HttpURLConnection
    ): HttpURLConnection {
        require(isPinnedModelDownloadUrl(initialUrl)) {
            "The model download URL is not an approved HTTPS Hugging Face artifact/CDN URL."
        }

        var currentUrl = initialUrl
        var redirectCount = 0
        while (true) {
            val current = newDownloadConnection(currentUrl, downloadedBytes, connectionFactory)
            activeConnections.add(current)
            try {
                // Register before connect(): cancellation may race with socket setup.
                downloadJob.ensureActive()
                connectOwnerInitiatedModelDownload(current)
                downloadJob.ensureActive()
                val status = current.responseCode
                if (status !in REDIRECT_STATUS_CODES) {
                    return current
                }

                check(redirectCount < MAX_DOWNLOAD_REDIRECTS) {
                    "The model server exceeded the maximum allowed redirect count."
                }
                val location = current.getHeaderField("Location")
                check(!location.isNullOrBlank()) {
                    "The model server returned a redirect without a Location header."
                }

                val nextUrl = URL(currentUrl, location)
                require(isAllowedModelDownloadUrl(nextUrl)) {
                    "The model server redirected to an unapproved host or non-HTTPS URL."
                }

                current.disconnect()
                activeConnections.remove(current)
                currentUrl = nextUrl
                redirectCount++
            } catch (error: Throwable) {
                activeConnections.remove(current)
                current.disconnect()
                throw error
            }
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
        check(sha256Matches(file, EXPECTED_SHA256)) {
            "The installed model failed its SHA-256 integrity check or could not be read. Re-download it from JARVIS Settings."
        }
        file
    }

    internal data class DownloadSpec(
        val url: String,
        val expectedBytes: Long,
        val expectedSha256: String,
        val minimumFreeBytesAfterDownload: Long = MIN_FREE_BYTES_AFTER_DOWNLOAD,
        val progressIntervalBytes: Long = PROGRESS_INTERVAL_BYTES
    )

    private val productionSpec = DownloadSpec(
        url = DOWNLOAD_URL,
        expectedBytes = EXPECTED_BYTES,
        expectedSha256 = EXPECTED_SHA256
    )

    suspend fun download(
        context: Context,
        onProgress: (Progress) -> Unit = {}
    ): File = downloadArtifact(
        context = context,
        spec = productionSpec,
        connectionFactory = { url -> url.openConnection() as HttpURLConnection },
        onProgress = onProgress
    )

    @OptIn(InternalCoroutinesApi::class)
    internal suspend fun downloadArtifact(
        context: Context,
        spec: DownloadSpec,
        connectionFactory: (URL) -> HttpURLConnection,
        onProgress: (Progress) -> Unit = {}
    ): File = withContext(Dispatchers.IO) {
        val appContext = context.applicationContext
        val destination = modelFile(appContext)
        val directory = destination.parentFile ?: error("Model storage directory is unavailable.")
        check(directory.mkdirs() || directory.isDirectory) { "Could not create the private model directory." }

        val partial = File(directory, destination.name + ".part")
        // Reuse only a complete, verified installation. If the destination is
        // present but fails either check, it is not a usable rollback candidate:
        // remove it before reserving space for the replacement so repair does not
        // require a second full model-sized allocation.
        val installedModelIsVerified = destination.isFile &&
            destination.length() == spec.expectedBytes &&
            sha256Matches(destination, spec.expectedSha256)
        if (installedModelIsVerified) {
            // Never leave an old interrupted update consuming another model-sized file.
            if (partial.exists()) {
                check(partial.delete()) { "Could not remove a stale partial model download." }
            }
            onProgress(Progress(spec.expectedBytes, spec.expectedBytes))
            return@withContext destination
        }
        if (destination.exists()) {
            check(destination.delete() || !destination.exists()) {
                "The existing unverified model could not be removed before repair."
            }
        }

        var downloadedBytes = if (partial.isFile) partial.length() else 0L
        if (downloadedBytes > spec.expectedBytes) {
            check(partial.delete()) { "Could not clear an oversized partial model download." }
            downloadedBytes = 0L
        }

        // A fully downloaded partial may only need final verification and installation.
        if (downloadedBytes == spec.expectedBytes) {
            if (sha256Matches(partial, spec.expectedSha256)) {
                // A cancellation during the potentially multi-gigabyte hash must
                // not cross the atomic-install boundary afterward.
                currentCoroutineContext().ensureActive()
                installVerifiedPartial(partial, destination)
                onProgress(Progress(spec.expectedBytes, spec.expectedBytes))
                return@withContext destination
            }
            check(partial.delete()) { "A corrupt completed partial model could not be removed." }
            downloadedBytes = 0L
        }

        val remainingBytes = spec.expectedBytes - downloadedBytes
        val available = StatFs(appContext.filesDir.absolutePath).availableBytes
        val requiredBytes = remainingBytes + spec.minimumFreeBytesAfterDownload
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

        val activeConnections = ConcurrentHashMap.newKeySet<HttpURLConnection>()
        val downloadJob = currentCoroutineContext().job
        // HttpURLConnection is blocking: ensure cancellation closes sockets immediately
        // instead of waiting for connect/read timeouts. The concurrent set includes
        // every redirect hop and the final response stream.
        val cancellationRegistration = downloadJob.invokeOnCompletion(
            onCancelling = true,
            invokeImmediately = true
        ) { cause ->
            if (cause != null) {
                // Disconnect on cancellation or exceptional completion. A failed
                // parent job must not leave a blocking socket alive either.
                activeConnections.forEach { active -> runCatching { active.disconnect() } }
            }
        }
        var connection: HttpURLConnection? = null
        try {
            connection = openModelDownloadResponse(
                initialUrl = URL(spec.url),
                downloadedBytes = downloadedBytes,
                activeConnections = activeConnections,
                downloadJob = downloadJob,
                connectionFactory = connectionFactory
            )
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
                val expectedRange = "bytes $downloadedBytes-${spec.expectedBytes - 1}/${spec.expectedBytes}"
                val actualRange = connection.getHeaderField("Content-Range")?.trim()
                if (actualRange != expectedRange) {
                    check(partial.delete() || !partial.exists()) {
                        "The server returned an invalid byte range and the partial file could not be removed."
                    }
                    val receivedRange = actualRange?.take(160) ?: "<missing>"
                    error(
                        "The model server returned an unexpected Content-Range " +
                            "(expected '$expectedRange', received '$receivedRange'). " +
                            "The partial download was discarded; retry to start again."
                    )
                }
            } else {
                check(responseCode == HttpURLConnection.HTTP_OK) {
                    "Model download failed with HTTP $responseCode."
                }
            }

            val expectedResponseBytes = spec.expectedBytes - downloadedBytes
            val declaredLength = connection.contentLengthLong
            if (declaredLength != -1L && declaredLength != expectedResponseBytes) {
                check(partial.delete() || !partial.exists()) {
                    "The model server returned an unexpected response length, and the partial file could not be removed."
                }
                error("The model server returned an unexpected response length. The partial download was discarded.")
            }

            onProgress(Progress(downloadedBytes, spec.expectedBytes))
            var lastReported = downloadedBytes
            FileOutputStream(partial, downloadedBytes > 0L).use { output ->
                connection.inputStream.use { input ->
                    val buffer = ByteArray(128 * 1024)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        // This transfer was explicitly started by the owner in Settings.
                        // Do not reapply the general network gate: model download is
                        // the sole documented Offline-only setup exception.
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloadedBytes += count
                        if (downloadedBytes > spec.expectedBytes) {
                            check(partial.delete() || !partial.exists()) {
                                "The downloaded model was oversized, and its partial file could not be removed."
                            }
                            error("The downloaded model is larger than expected.")
                        }
                        digest.update(buffer, 0, count)
                        output.write(buffer, 0, count)
                        if (downloadedBytes - lastReported >= spec.progressIntervalBytes) {
                            onProgress(Progress(downloadedBytes, spec.expectedBytes))
                            lastReported = downloadedBytes
                        }
                    }
                }
                output.fd.sync()
            }

            currentCoroutineContext().ensureActive()
            check(downloadedBytes == spec.expectedBytes) {
                "The model download was incomplete ($downloadedBytes of $spec.expectedBytes bytes)."
            }
            val actualSha = digest.digest().joinToString("") { "%02x".format(Locale.ROOT, it.toInt() and 0xff) }
            if (actualSha != spec.expectedSha256) {
                check(partial.delete() || !partial.exists()) {
                    "The downloaded model failed its SHA-256 integrity check, and the rejected partial file could not be removed."
                }
                error("The downloaded model failed its SHA-256 integrity check. The file was rejected.")
            }

            // Treat installation as the commit point: cancellation observed
            // before it leaves the verified bytes resumable but not installed.
            currentCoroutineContext().ensureActive()
            installVerifiedPartial(partial, destination)
            onProgress(Progress(spec.expectedBytes, spec.expectedBytes))
            destination
        } catch (error: Throwable) {
            // Keep a bounded partial for a later Range request after a transient
            // network failure or user cancellation. It is never loaded directly:
            // the entire file must pass the pinned SHA-256 before installation.
            if (partial.exists() && partial.length() > spec.expectedBytes) {
                partial.delete()
            }
            throw error
        } finally {
            cancellationRegistration.dispose()
            activeConnections.forEach { active -> runCatching { active.disconnect() } }
            activeConnections.clear()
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

    internal suspend fun sha256Matches(
        file: File,
        expectedSha256: String,
        openInputStream: () -> java.io.InputStream = { file.inputStream() }
    ): Boolean {
        return try {
            sha256(openInputStream) == expectedSha256
        } catch (cancelled: CancellationException) {
            throw cancelled
        } catch (_: Exception) {
            false
        }
    }

    private suspend fun sha256(file: File): String = sha256 { file.inputStream() }

    private suspend fun sha256(openInputStream: () -> java.io.InputStream): String {
        val coroutineContext = currentCoroutineContext()
        val digest = MessageDigest.getInstance("SHA-256")
        openInputStream().buffered().use { input ->
            val buffer = ByteArray(128 * 1024)
            while (true) {
                coroutineContext.ensureActive()
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        coroutineContext.ensureActive()
        return digest.digest().joinToString("") { "%02x".format(Locale.ROOT, it.toInt() and 0xff) }
    }
}
