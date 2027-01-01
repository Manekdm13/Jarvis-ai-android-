package com.manekdm13.jarvis

import android.content.Context
import android.os.StatFs
import android.os.SystemClock
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.security.MessageDigest

/**
 * Downloads one immutable, license-declared LiteRT-LM model into private app storage.
 * The model is deliberately not bundled in the APK.
 */
internal class LocalModelManager(context: Context) {
    private val appContext = context.applicationContext ?: context
    private val downloadMutex = Mutex()
    private val modelDirectory = File(appContext.filesDir, "models")
    val modelFile: File
        get() = File(modelDirectory, MODEL_FILE_NAME)

    fun partialDownloadBytes(): Long {
        val partial = File(modelDirectory, "$MODEL_FILE_NAME.part")
        return partial.takeIf { it.isFile && it.length() in 1 until MODEL_SIZE_BYTES }?.length() ?: 0L
    }

    fun isDownloaded(): Boolean =
        modelFile.isFile && modelFile.length() == MODEL_SIZE_BYTES

    suspend fun verifyInstalledModel(): Boolean = withContext(Dispatchers.IO) {
        val file = modelFile
        file.isFile &&
            file.length() == MODEL_SIZE_BYTES &&
            LocalModelSecurity.sha256(file) == MODEL_SHA256
    }

    suspend fun download(onProgress: suspend (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> }) {
        withContext(Dispatchers.IO) {
            downloadMutex.withLock {
                if (verifyInstalledModel()) {
                    onProgress(MODEL_SIZE_BYTES, MODEL_SIZE_BYTES)
                    return@withLock
                }
                requireOnlineAiEnabled()
                val downloadDeadline = SystemClock.elapsedRealtime() + MAX_DOWNLOAD_DURATION_MS
                check(modelDirectory.exists() || modelDirectory.mkdirs()) {
                    "JARVIS could not create its private model storage directory."
                }

                val temporary = File(modelDirectory, "$MODEL_FILE_NAME.part")
                var connection: HttpURLConnection? = null
                try {
                    val existingBytes = if (temporary.isFile) temporary.length() else 0L
                    if (existingBytes >= MODEL_SIZE_BYTES) {
                        if (existingBytes == MODEL_SIZE_BYTES &&
                            LocalModelSecurity.sha256(temporary) == MODEL_SHA256
                        ) {
                            requireOnlineAiEnabled()
                            LocalModelSecurity.promoteAtomically(temporary, modelFile)
                            check(modelFile.isFile && modelFile.length() == MODEL_SIZE_BYTES) {
                                "The verified model could not be committed to private storage."
                            }
                            onProgress(MODEL_SIZE_BYTES, MODEL_SIZE_BYTES)
                            return@withLock
                        }
                        temporary.delete()
                    }

                    val requestedOffset = LocalModelDownloadResumePolicy.resumeOffset(
                        if (temporary.isFile) temporary.length() else 0L,
                        MODEL_SIZE_BYTES
                    )
                    val requiredBytes = MODEL_SIZE_BYTES - requestedOffset + MINIMUM_DOWNLOAD_HEADROOM_BYTES
                    if (availableBytes() < requiredBytes) {
                        val requiredMiB = (requiredBytes + 1024 * 1024 - 1) / (1024 * 1024)
                        throw java.io.IOException(
                            "JARVIS needs at least $requiredMiB MiB of free internal storage to continue the offline model download."
                        )
                    }
                    connection = openModelConnection(MODEL_URL, requestedOffset)
                    if (SystemClock.elapsedRealtime() >= downloadDeadline) {
                        throw java.io.IOException("The offline model download exceeded its 15-minute safety deadline.")
                    }
                    val status = connection.responseCode
                    val writeOffset = when {
                        requestedOffset == 0L && status == HttpURLConnection.HTTP_OK -> 0L
                        requestedOffset > 0L && status == HttpURLConnection.HTTP_PARTIAL -> {
                            check(
                                LocalModelDownloadResumePolicy.isExpectedContentRange(
                                    connection.getHeaderField("Content-Range"),
                                    requestedOffset,
                                    MODEL_SIZE_BYTES
                                )
                            ) { "The model server returned an invalid byte range." }
                            requestedOffset
                        }
                        // Some mirrors ignore Range. Their full 200 response is safe
                        // only when the partial file is truncated before writing.
                        requestedOffset > 0L && status == HttpURLConnection.HTTP_OK -> {
                            temporary.delete()
                            0L
                        }
                        else -> throw java.io.IOException("Model download returned HTTP $status.")
                    }
                    val expectedResponseBytes = LocalModelDownloadResumePolicy.expectedResponseBytes(
                        writeOffset,
                        MODEL_SIZE_BYTES
                    )
                    val declaredLength = connection.getHeaderFieldLong("Content-Length", -1L)
                    check(declaredLength == -1L || declaredLength == expectedResponseBytes) {
                        "The model server reported an unexpected response size."
                    }

                    val digest = MessageDigest.getInstance("SHA-256")
                    if (writeOffset > 0L) {
                        temporary.inputStream().buffered().use { input ->
                            val buffer = ByteArray(64 * 1024)
                            while (true) {
                                val count = input.read(buffer)
                                if (count < 0) break
                                digest.update(buffer, 0, count)
                            }
                        }
                    }
                    var total = writeOffset
                    onProgress(total, MODEL_SIZE_BYTES)
                    connection.inputStream.use { input ->
                        FileOutputStream(temporary, writeOffset > 0L).use { fileOutput ->
                            val output = fileOutput.buffered(128 * 1024)
                            try {
                                val buffer = ByteArray(128 * 1024)
                                while (true) {
                                    currentCoroutineContext().ensureActive()
                                    if (SystemClock.elapsedRealtime() >= downloadDeadline) {
                                        throw java.io.IOException("The offline model download exceeded its 15-minute safety deadline.")
                                    }
                                    val count = input.read(buffer)
                                    if (count < 0) break
                                    if (SystemClock.elapsedRealtime() >= downloadDeadline) {
                                        throw java.io.IOException("The offline model download exceeded its 15-minute safety deadline.")
                                    }
                                    total += count
                                    check(total <= MODEL_SIZE_BYTES) {
                                        "The downloaded model exceeded its pinned size limit."
                                    }
                                    digest.update(buffer, 0, count)
                                    output.write(buffer, 0, count)
                                    onProgress(total, MODEL_SIZE_BYTES)
                                }
                                // Flush userspace buffers and ask the filesystem to
                                // persist the verified bytes before the atomic rename.
                                output.flush()
                                fileOutput.fd.sync()
                            } finally {
                                output.close()
                            }
                        }
                    }
                    check(total == MODEL_SIZE_BYTES) {
                        "The downloaded model is incomplete ($total of $MODEL_SIZE_BYTES bytes)."
                    }
                    val actualDigest = digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
                    check(actualDigest == MODEL_SHA256) {
                        "The downloaded model failed its pinned SHA-256 integrity check."
                    }
                    // A mode change aborts active network connections. If it occurs
                    // after the last byte, keep the verified .part file for a later
                    // explicitly online retry rather than discarding 328 MiB.
                    try {
                        requireOnlineAiEnabled()
                    } catch (error: IllegalStateException) {
                        throw java.io.IOException("Model promotion paused because online AI is disabled.", error)
                    }
                    LocalModelSecurity.promoteAtomically(temporary, modelFile)
                    check(modelFile.isFile && modelFile.length() == MODEL_SIZE_BYTES) {
                        "The verified model could not be committed to private storage."
                    }
                } catch (cancelled: kotlinx.coroutines.CancellationException) {
                    // Keep the untrusted partial bytes only as a resumable prefix.
                    // They are rehashed and the final full-file SHA-256 is mandatory.
                    throw cancelled
                } catch (error: java.io.IOException) {
                    // Transient network, deadline, or filesystem interruption: retain
                    // the prefix so the next explicit download can resume it safely.
                    throw error
                } catch (error: Throwable) {
                    temporary.delete()
                    throw error
                } finally {
                    connection?.let(AiNetworkConnections.registry::release)
                }
            }
        }
    }

    private fun requireOnlineAiEnabled() {
        val mode = AiNetworkPolicy.readMode(
            appContext.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
        )
        AiNetworkPolicy.requireOnlineAiEnabled(mode)
    }

    private fun availableBytes(): Long =
        StatFs(appContext.filesDir.absolutePath).availableBytes

    private fun openModelConnection(initialUrl: String, rangeStart: Long = 0L): HttpURLConnection {
        var current = URL(initialUrl)
        repeat(MAX_REDIRECTS + 1) { redirectCount ->
            val uri = current.toURI()
            require(LocalModelSecurity.isAllowedRedirectUri(uri)) {
                "The model server redirected to an untrusted HTTPS host."
            }
            val connection = AiNetworkConnections.registry.open(
                connectionFactory = { current.openConnection() as HttpURLConnection },
                ensureAllowed = {
                    try {
                        requireOnlineAiEnabled()
                    } catch (error: IllegalStateException) {
                        throw java.io.IOException("Model download paused because online AI is disabled.", error)
                    }
                },
                configure = { raw ->
                    raw.apply {
                        instanceFollowRedirects = false
                        connectTimeout = CONNECT_TIMEOUT_MS
                        readTimeout = READ_TIMEOUT_MS
                        requestMethod = "GET"
                        setRequestProperty("Accept", "application/octet-stream")
                        setRequestProperty("Accept-Encoding", "identity")
                        setRequestProperty("User-Agent", "JARVIS-Android-Model-Installer")
                        if (rangeStart > 0L) setRequestProperty("Range", "bytes=$rangeStart-")
                    }
                }
            )
            val status = try {
                connection.responseCode
            } catch (error: Throwable) {
                AiNetworkConnections.registry.release(connection)
                throw error
            }
            if (status in REDIRECT_CODES) {
                val location = connection.getHeaderField("Location")
                AiNetworkConnections.registry.release(connection)
                check(redirectCount < MAX_REDIRECTS && !location.isNullOrBlank()) {
                    "The model server returned too many or an invalid redirects."
                }
                current = URL(current, location)
            } else {
                return connection
            }
        }
        error("The model server returned too many redirects.")
    }

    companion object {
        const val MODEL_FILE_NAME = "Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
        const val MODEL_SIZE_BYTES = 343_490_560L
        const val MODEL_SHA256 = "bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0"
        const val MODEL_REVISION = "8d42ab5f1db14cad987fac57aeb17d070f9e180d"
        const val MODEL_URL =
            "https://huggingface.co/litert-community/Qwen3-0.6B/resolve/$MODEL_REVISION/$MODEL_FILE_NAME?download=true"
        private const val MINIMUM_DOWNLOAD_HEADROOM_BYTES = 128L * 1024 * 1024
        private const val CONNECT_TIMEOUT_MS = 20_000
        private const val READ_TIMEOUT_MS = 60_000
        private const val MAX_DOWNLOAD_DURATION_MS = 15 * 60 * 1_000L
        private const val MAX_REDIRECTS = 5
        private val REDIRECT_CODES = setOf(301, 302, 303, 307, 308)
    }
}

internal object LocalModelSecurity {
    /**
     * Exact delivery hosts only. A suffix check would trust arbitrary user-controlled
     * Hugging Face subdomains, unnecessarily expanding the model-download trust boundary.
     */
    fun isAllowedRedirectHost(host: String): Boolean =
        host.lowercase(java.util.Locale.ROOT) in ALLOWED_MODEL_DELIVERY_HOSTS

    /**
     * Promote a fully size- and digest-verified model using a same-filesystem atomic
     * rename. Do not fall back to a copy/non-atomic replacement: a crash during that
     * fallback could destroy a previously installed model.
     */
    fun promoteAtomically(temporary: File, destination: File) {
        require(temporary.isFile) { "Verified model temporary file is missing." }
        require(temporary.parentFile?.canonicalFile == destination.parentFile?.canonicalFile) {
            "Model promotion must stay within the same private storage directory."
        }
        Files.move(
            temporary.toPath(),
            destination.toPath(),
            StandardCopyOption.ATOMIC_MOVE,
            StandardCopyOption.REPLACE_EXISTING
        )
    }

    // Exact FQDNs from Hugging Face's current download firewall guidance,
    // plus the legacy LFS/Xet names observed in older Hub delivery paths.
    // Never replace this with a broad suffix rule: the file is executable model input.
    private val ALLOWED_MODEL_DELIVERY_HOSTS = setOf(
        "huggingface.co",
        "cas-server.xethub.hf.co",
        "cas-server.xethub-eu.hf.co",
        "transfer.xethub.hf.co",
        "transfer.xethub-eu.hf.co",
        "us.aws.cdn.hf.co",
        "us.gcp.cdn.hf.co",
        "cdn-lfs-us-1.hf.co",
        "cdn-lfs-eu-1.hf.co",
        "cdn-lfs.hf.co",
        "cdn-lfs.huggingface.co",
        "cas-bridge.xethub.hf.co"
    )

    fun isAllowedRedirectUri(uri: URI): Boolean =
        uri.scheme?.equals("https", ignoreCase = true) == true &&
            uri.userInfo == null &&
            (uri.port == -1 || uri.port == 443) &&
            isAllowedRedirectHost(uri.host.orEmpty())

    fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }
}
