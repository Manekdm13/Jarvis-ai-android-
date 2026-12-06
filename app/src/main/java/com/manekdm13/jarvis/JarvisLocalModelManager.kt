package com.manekdm13.jarvis

import android.content.Context
import android.os.StatFs
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

internal object JarvisLocalModelManager {
    const val MODEL_LABEL = "Qwen3 0.6B INT4"
    const val MODEL_SIZE_LABEL = "about 328 MiB"
    private const val MODEL_FILE_NAME = "Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
    // INT4 weights reduce the on-device download footprint. LiteRT-LM 0.19.1 is required.
    // This export uses external weights that are unsupported by the 0.18.x Android runtime.
    private const val MODEL_URL =
        "https://huggingface.co/litert-community/Qwen3-0.6B/resolve/8d42ab5f1db14cad987fac57aeb17d070f9e180d/Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
    private const val EXPECTED_SHA256 =
        "bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0"
    private const val MIN_MODEL_BYTES = 300L * 1024L * 1024L
    private const val MAX_MODEL_BYTES = 400L * 1024L * 1024L

    @Volatile
    private var verifiedFileFingerprint: String? = null

    fun modelFile(context: Context): File =
        File(File(context.filesDir, "ai-models/qwen3-0.6b"), MODEL_FILE_NAME)

    fun isInstalled(context: Context): Boolean {
        val file = modelFile(context)
        val marker = File(file.parentFile, "${MODEL_FILE_NAME}.sha256")
        return file.isFile &&
            file.length() in MIN_MODEL_BYTES..MAX_MODEL_BYTES &&
            marker.isFile &&
            runCatching { marker.readText().trim() == EXPECTED_SHA256 }.getOrDefault(false)
    }

    suspend fun verifyInstalled(context: Context): Boolean = withContext(Dispatchers.IO) {
        if (!isInstalled(context)) return@withContext false
        val file = modelFile(context)
        val fingerprint = "${file.absolutePath}:${file.length()}:${file.lastModified()}"
        if (verifiedFileFingerprint == fingerprint) return@withContext true
        val valid = runCatching { sha256(file).equals(EXPECTED_SHA256, ignoreCase = true) }
            .getOrDefault(false)
        if (valid) {
            verifiedFileFingerprint = fingerprint
        } else {
            verifiedFileFingerprint = null
            File(file.parentFile, "${MODEL_FILE_NAME}.sha256").delete()
        }
        valid
    }

    suspend fun download(
        context: Context,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit = { _, _ -> }
    ): File = withContext(Dispatchers.IO) {
        if (verifyInstalled(context)) return@withContext modelFile(context)

        val target = modelFile(context)
        val parent = checkNotNull(target.parentFile)
        check(parent.exists() || parent.mkdirs()) { "Could not create private model storage." }
        val partial = File(parent, "${MODEL_FILE_NAME}.part")
        val marker = File(parent, "${MODEL_FILE_NAME}.sha256")

        val connection = (URL(MODEL_URL).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 30_000
            readTimeout = 60_000
            instanceFollowRedirects = true
            setRequestProperty("User-Agent", "JARVIS-Android/3.0")
        }

        try {
            val response = connection.responseCode
            check(response in 200..299) { "Model download failed with HTTP $response." }
            check(connection.url.protocol.equals("https", ignoreCase = true)) {
                "Model download redirected to a non-HTTPS URL."
            }
            val expectedLength = connection.contentLengthLong
            if (expectedLength > 0L) {
                require(expectedLength in MIN_MODEL_BYTES..MAX_MODEL_BYTES) {
                    "The model server returned an unexpected file size ($expectedLength bytes)."
                }
            }
            val requiredStorage = (expectedLength.takeIf { it > 0L } ?: MAX_MODEL_BYTES) +
                128L * 1024L * 1024L
            val available = StatFs(context.filesDir.absolutePath).availableBytes
            require(available >= requiredStorage) {
                "Not enough free storage. JARVIS needs the model size plus temporary download space."
            }

            var downloaded = 0L
            connection.inputStream.buffered().use { input ->
                FileOutputStream(partial).buffered().use { output ->
                    val buffer = ByteArray(DEFAULT_BUFFER_SIZE * 4)
                    while (true) {
                        currentCoroutineContext().ensureActive()
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloaded += count
                        require(downloaded <= MAX_MODEL_BYTES) { "The downloaded model exceeded the safe size limit." }
                        output.write(buffer, 0, count)
                        onProgress(downloaded, expectedLength)
                    }
                    output.flush()
                }
            }

            require(downloaded in MIN_MODEL_BYTES..MAX_MODEL_BYTES) {
                "The downloaded model is incomplete or has an unexpected size."
            }
            if (expectedLength > 0L) {
                require(downloaded == expectedLength) { "The model download was incomplete. Please retry." }
            }
            val actualHash = sha256(partial)
            require(actualHash.equals(EXPECTED_SHA256, ignoreCase = true)) {
                "Model integrity check failed. The incomplete or changed file was rejected."
            }

            if (target.exists()) check(target.delete()) { "Could not replace the previous model file." }
            check(partial.renameTo(target)) { "Could not move the verified model into private storage." }
            marker.writeText(EXPECTED_SHA256)
            verifiedFileFingerprint = "${target.absolutePath}:${target.length()}:${target.lastModified()}"
            target
        } catch (error: Exception) {
            partial.delete()
            throw error
        } finally {
            connection.disconnect()
        }
    }

    internal fun sha256(file: File): String {
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(DEFAULT_BUFFER_SIZE * 4)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }
}
