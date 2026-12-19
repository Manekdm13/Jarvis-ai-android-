package com.manekdm13.jarvis

import android.content.Context
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/**
 * Explicit, integrity-pinned model download into app-private storage.
 * This class never starts a download by itself; the UI must call download()
 * only after the user confirms the model size and network/storage conditions.
 */
internal class LiteRtModelStore(context: Context) {
    private val appContext = context.applicationContext
    val modelFile: File get() = File(appContext.filesDir, MODEL_FILE_NAME)

    suspend fun download(onProgress: suspend (downloadedBytes: Long, totalBytes: Long) -> Unit) {
        withContext(Dispatchers.IO) {
            val connectivity = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as ConnectivityManager
            val network = connectivity.activeNetwork
            val capabilities = network?.let(connectivity::getNetworkCapabilities)
            check(capabilities?.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) == true &&
                capabilities.hasCapability(NetworkCapabilities.NET_CAPABILITY_NOT_METERED)) {
                "Connect to an unmetered Wi-Fi network before downloading the 614 MB local model."
            }
            val temporary = File(appContext.filesDir, "${MODEL_FILE_NAME}.part")
            val requiredFree = (MODEL_SIZE_BYTES - temporary.length()).coerceAtLeast(0L) + MIN_FREE_SPACE_BYTES
            check(appContext.filesDir.usableSpace >= requiredFree) {
                "Not enough free internal storage. Free at least ${formatBytes(requiredFree)} and try again."
            }

            var offset = temporary.length()
            if (offset > MODEL_SIZE_BYTES) {
                temporary.delete()
                offset = 0L
            }

            val connection = (URL(MODEL_URL).openConnection() as HttpURLConnection).apply {
                requestMethod = "GET"
                connectTimeout = 30_000
                readTimeout = 60_000
                instanceFollowRedirects = true
                setRequestProperty("Accept", "application/octet-stream")
                if (offset > 0L) setRequestProperty("Range", "bytes=$offset-")
            }

            try {
                val status = connection.responseCode
                check(status == HttpURLConnection.HTTP_OK || status == HttpURLConnection.HTTP_PARTIAL) {
                    "Model download returned HTTP $status."
                }
                val append = offset > 0L && status == HttpURLConnection.HTTP_PARTIAL
                if (!append) {
                    temporary.delete()
                    offset = 0L
                }
                val total = MODEL_SIZE_BYTES
                var downloaded = offset
                var lastProgressUpdate = offset
                connection.inputStream.use { input ->
                    FileOutputStream(temporary, append).use { output ->
                        val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
                        while (true) {
                            currentCoroutineContext().ensureActive()
                            val count = input.read(buffer)
                            if (count < 0) break
                            output.write(buffer, 0, count)
                            downloaded += count
                            check(downloaded <= total) { "Downloaded model is larger than the trusted manifest." }
                            if (downloaded - lastProgressUpdate >= PROGRESS_INTERVAL_BYTES || downloaded == total) {
                                withContext(Dispatchers.Main) { onProgress(downloaded, total) }
                                lastProgressUpdate = downloaded
                            }
                        }
                        output.fd.sync()
                    }
                }
                check(downloaded == total && temporary.length() == total) {
                    "Model download is incomplete (${formatBytes(downloaded)} of ${formatBytes(total)}). Retry to resume."
                }
                val actualHash = sha256(temporary)
                check(actualHash.equals(MODEL_SHA256, ignoreCase = true)) {
                    temporary.delete()
                    "Model integrity check failed. The incomplete or modified file was discarded."
                }
                if (modelFile.exists()) check(modelFile.delete()) {
                    "Could not replace the previous local model file."
                }
                check(temporary.renameTo(modelFile)) {
                    "Could not atomically install the verified model in private storage."
                }
            } finally {
                connection.disconnect()
            }
        }
    }

    fun isReady(): Boolean =
        modelFile.isFile && modelFile.length() == MODEL_SIZE_BYTES &&
            runCatching { sha256(modelFile).equals(MODEL_SHA256, ignoreCase = true) }.getOrDefault(false)

    private fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it) }
    }

    private fun formatBytes(bytes: Long): String =
        "%.1f MB".format(bytes / (1024.0 * 1024.0))

    companion object {
        const val MODEL_FILE_NAME = "jarvis-model.litertlm"
        const val MODEL_SIZE_BYTES = 613_722_264L
        const val MODEL_SHA256 = "c5f39b4191926786c3e6668b62af4d6eb15248dfc7a5348252a9b406f33f2108"
        const val MODEL_URL =
            "https://huggingface.co/litert-community/Qwen3-0.6B/resolve/e6687177e00897731e7716267eebd4eba0dde7c2/Qwen3-0.6B.litertlm"
        private const val MIN_FREE_SPACE_BYTES = 64L * 1024L * 1024L
        private const val PROGRESS_INTERVAL_BYTES = 1024L * 1024L
    }
}
