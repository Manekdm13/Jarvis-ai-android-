package com.manekdm13.jarvis

import android.content.Context
import java.io.File
import java.io.FileOutputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

/**
 * User-triggered acquisition of a pinned Gemma 3 1B INT4 LiteRT-LM artifact.
 * No download happens at startup. The file is verified before it can be loaded.
 */
internal object GemmaModelCatalog {
    const val MODEL_BYTES = 584_417_280L
    const val SHA256 = "1325ae366d31950f137c9c357b9fa89448b176d76998180c08ceaca78bba98be"
    const val TERMS_URL = "https://ai.google.dev/gemma/terms"
    const val PROHIBITED_USE_URL = "https://ai.google.dev/gemma/prohibited_use_policy"
    private const val MODEL_DIRECTORY = "models"
    private const val MODEL_FILE_NAME = "jarvis-model.litertlm"
    private const val MODEL_URL =
        "https://huggingface.co/prathameshchougale/saley-gemma-3-1b-it-litertlm/resolve/b8a15be0bb0c7eba428f7e5830a40ccb1b662751/gemma3-1b-it-int4.litertlm"

    fun modelFile(context: Context): File =
        File(File(context.applicationContext.filesDir, MODEL_DIRECTORY), MODEL_FILE_NAME)

    fun install(
        context: Context,
        onProgress: (downloadedBytes: Long, totalBytes: Long) -> Unit
    ): File {
        val directory = modelFile(context).parentFile
            ?: error("Could not resolve the private model directory.")
        check(directory.exists() || directory.mkdirs()) {
            "Could not create JARVIS's private model directory."
        }
        check(directory.usableSpace >= MODEL_BYTES + 128L * 1024L * 1024L) {
            "Not enough free storage for the 584 MB model and verification workspace."
        }

        val destination = modelFile(context)
        val temporary = File(directory, "${destination.name}.download")
        temporary.delete()

        val connection = (URL(MODEL_URL).openConnection() as HttpURLConnection).apply {
            connectTimeout = 30_000
            readTimeout = 120_000
            instanceFollowRedirects = true
            requestMethod = "GET"
            setRequestProperty("Accept", "application/octet-stream")
            setRequestProperty("User-Agent", "JARVIS-Android-LocalModel/1.0")
        }
        try {
            val responseCode = connection.responseCode
            check(responseCode in 200..299) {
                "Model download returned HTTP $responseCode."
            }
            val declaredLength = connection.contentLengthLong
            check(declaredLength == -1L || declaredLength == MODEL_BYTES) {
                "The model server returned an unexpected file size; refusing the download."
            }

            var downloaded = 0L
            connection.inputStream.buffered().use { input ->
                FileOutputStream(temporary).buffered().use { output ->
                    val buffer = ByteArray(1024 * 1024)
                    while (true) {
                        val count = input.read(buffer)
                        if (count < 0) break
                        downloaded += count
                        check(downloaded <= MODEL_BYTES) {
                            "The model download exceeded the pinned file size."
                        }
                        output.write(buffer, 0, count)
                        if (downloaded % (1024L * 1024L) < count) {
                            onProgress(downloaded, MODEL_BYTES)
                        }
                    }
                }
            }

            check(downloaded == MODEL_BYTES && temporary.length() == MODEL_BYTES) {
                "The model download was incomplete ($downloaded of $MODEL_BYTES bytes)."
            }
            check(temporary.sha256().equals(SHA256, ignoreCase = true)) {
                "The downloaded model failed SHA-256 verification; it was not activated."
            }
            if (destination.exists()) check(destination.delete()) {
                "Could not replace the previous local model."
            }
            check(temporary.renameTo(destination)) {
                "Could not move the verified model into private app storage."
            }
            onProgress(MODEL_BYTES, MODEL_BYTES)
            return destination
        } finally {
            connection.disconnect()
            if (temporary.exists()) temporary.delete()
        }
    }

    private fun File.sha256(): String {
        val digest = MessageDigest.getInstance("SHA-256")
        inputStream().buffered().use { input ->
            val buffer = ByteArray(1024 * 1024)
            while (true) {
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        return digest.digest().joinToString("") { byte ->
            "%02x".format(byte.toInt() and 0xff)
        }
    }
}
