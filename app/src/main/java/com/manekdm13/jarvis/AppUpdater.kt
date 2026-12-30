package com.manekdm13.jarvis

import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Environment
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.delay
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest

data class JarvisUpdate(val versionName: String, val apkUrl: String, val sha256: String, val sizeBytes: Long)

object AppUpdater {
    private const val RELEASE_API =
        "https://api.github.com/repos/Manekdm13/Jarvis-ai-android-/releases/latest"
    private const val PACKAGE_NAME = "com.manekdm13.jarvis"
    // SHA-256 of the dedicated clean-install JARVIS release certificate.
    private const val RELEASE_CERT_SHA256 =
        "ac77bd88ea8743994e3a77e84998a52808009273a5e63ecde2589d4946e2b7ae"
    private const val MAX_RELEASE_METADATA_BYTES = 256 * 1024
    private const val MAX_APK_BYTES = 250L * 1024 * 1024
    private const val MAX_DOWNLOAD_POLLS = 600

    suspend fun check(): JarvisUpdate? = withContext(Dispatchers.IO) {
        val connection = (URL(RELEASE_API).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 12_000
            readTimeout = 12_000
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("X-GitHub-Api-Version", "2022-11-28")
        }
        try {
            if (connection.responseCode !in 200..299) return@withContext null
            val bytes = connection.inputStream.use { input ->
                val output = java.io.ByteArrayOutputStream()
                val buffer = ByteArray(8192)
                var total = 0
                while (true) {
                    val count = input.read(buffer)
                    if (count < 0) break
                    total += count
                    require(total <= MAX_RELEASE_METADATA_BYTES) { "Release metadata is too large." }
                    output.write(buffer, 0, count)
                }
                output.toByteArray()
            }
            val release = JSONObject(String(bytes, Charsets.UTF_8))
            val version = release.optString("tag_name").removePrefix("v")
            if (!AppUpdateSecurity.isValidVersion(version) ||
                compareVersions(version, BuildConfig.VERSION_NAME) <= 0
            ) return@withContext null

            val assets = release.optJSONArray("assets") ?: return@withContext null
            for (index in 0 until assets.length()) {
                val asset = assets.getJSONObject(index)
                if (asset.optString("name") != "app-release.apk") continue
                val url = asset.optString("browser_download_url")
                val digest = AppUpdateSecurity.normalizeSha256(asset.optString("digest"))
                val sizeBytes = asset.optLong("size", -1L)
                if (digest == null || !AppUpdateSecurity.isTrustedReleaseUrl(url) ||
                    !AppUpdateSecurity.isValidApkSize(sizeBytes, MAX_APK_BYTES)
                ) {
                    return@withContext null
                }
                return@withContext JarvisUpdate(version, url, digest, sizeBytes)
            }
            null
        } finally {
            connection.disconnect()
        }
    }

    suspend fun downloadAndInstall(context: Context, update: JarvisUpdate) =
        withContext(Dispatchers.IO) {
            require(AppUpdateSecurity.isValidVersion(update.versionName)) {
                "Update version is invalid."
            }
            require(AppUpdateSecurity.isTrustedReleaseUrl(update.apkUrl)) {
                "Update URL is not an official JARVIS GitHub release asset."
            }
            val expectedDigest = AppUpdateSecurity.normalizeSha256(update.sha256)
                ?: throw IllegalArgumentException("Update has no valid SHA-256 digest.")
            require(AppUpdateSecurity.isValidApkSize(update.sizeBytes, MAX_APK_BYTES)) {
                "Update APK size is outside the permitted range."
            }

            val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            val fileName = "jarvis-update-${update.versionName}.apk"
            val destination = File(
                context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
                    ?: throw IllegalStateException("JARVIS update storage is unavailable."),
                fileName
            )
            destination.parentFile?.let { check(it.exists() || it.mkdirs()) }
            destination.delete()
            val request = DownloadManager.Request(Uri.parse(update.apkUrl))
                .setTitle("JARVIS update ${update.versionName}")
                .setDescription("Downloading the latest JARVIS update")
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setAllowedOverRoaming(false)
                .setDestinationInExternalFilesDir(
                    context,
                    Environment.DIRECTORY_DOWNLOADS,
                    fileName
                )
            val downloadId = manager.enqueue(request)
            var completedUri: Uri? = null
            try {
                for (attempt in 0 until MAX_DOWNLOAD_POLLS) {
                    currentCoroutineContext().ensureActive()
                    val query = DownloadManager.Query().setFilterById(downloadId)
                    manager.query(query)?.use { cursor ->
                        if (cursor.moveToFirst()) {
                            when (cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))) {
                                DownloadManager.STATUS_SUCCESSFUL ->
                                    completedUri = manager.getUriForDownloadedFile(downloadId)
                                DownloadManager.STATUS_FAILED ->
                                    throw IllegalStateException("Android could not download the update.")
                            }
                        }
                    }
                    if (completedUri != null) break
                    delay(500)
                }
                val apkUri = completedUri
                    ?: throw IllegalStateException("The update download timed out.")
                check(destination.isFile && destination.length() == update.sizeBytes) {
                    "Downloaded update APK size does not match the signed release metadata."
                }
                check(AppUpdateSecurity.sha256(destination) == expectedDigest) {
                    "Downloaded update failed its published SHA-256 integrity check."
                }
                verifyApkIdentity(context, destination, update.versionName)
                withContext(Dispatchers.Main) {
                    val installIntent = Intent(Intent.ACTION_VIEW).apply {
                        setDataAndType(apkUri, "application/vnd.android.package-archive")
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    context.startActivity(installIntent)
                }
            } catch (error: Throwable) {
                manager.remove(downloadId)
                destination.delete()
                throw error
            }
        }

    private fun verifyApkIdentity(context: Context, apk: File, expectedVersion: String) {
        val packageManager = context.packageManager
        val packageInfo = if (Build.VERSION.SDK_INT >= 33) {
            packageManager.getPackageArchiveInfo(
                apk.absolutePath,
                PackageManager.PackageInfoFlags.of(PackageManager.GET_SIGNING_CERTIFICATES.toLong())
            )
        } else {
            @Suppress("DEPRECATION")
            packageManager.getPackageArchiveInfo(
                apk.absolutePath,
                if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
                else PackageManager.GET_SIGNATURES
            )
        } ?: throw IllegalStateException("Downloaded file is not a readable Android APK.")

        require(packageInfo.packageName == PACKAGE_NAME) {
            "Downloaded APK has an unexpected Android package identity."
        }
        require(packageInfo.versionName == expectedVersion) {
            "Downloaded APK version does not match the release metadata."
        }

        val signatures = if (Build.VERSION.SDK_INT >= 28) {
            packageInfo.signingInfo?.apkContentsSigners
        } else {
            @Suppress("DEPRECATION")
            packageInfo.signatures
        }
        require(signatures?.size == 1) {
            "Downloaded APK does not have the expected single release signer."
        }
        val actualFingerprint = MessageDigest.getInstance("SHA-256")
            .digest(signatures!!.single().toByteArray())
            .joinToString("") { "%02x".format(it) }
        require(actualFingerprint == RELEASE_CERT_SHA256) {
            "Downloaded APK signing certificate does not match the trusted JARVIS release identity."
        }
    }

    private fun compareVersions(first: String, second: String): Int {
        val a = first.split(".").map { it.toInt() }
        val b = second.split(".").map { it.toIntOrNull() ?: 0 }
        for (index in 0 until maxOf(a.size, b.size)) {
            val difference = (a.getOrElse(index) { 0 }).compareTo(b.getOrElse(index) { 0 })
            if (difference != 0) return difference
        }
        return 0
    }
}

internal object AppUpdateSecurity {
    private const val RELEASE_PATH_PREFIX =
        "/Manekdm13/Jarvis-ai-android-/releases/download/"

    fun isValidVersion(value: String): Boolean =
        value.matches(Regex("[0-9]{1,5}\\.[0-9]{1,5}\\.[0-9]{1,5}"))

    fun isTrustedReleaseUrl(value: String): Boolean = runCatching {
        val uri = java.net.URI(value)
        uri.scheme == "https" &&
            uri.host.equals("github.com", ignoreCase = true) &&
            uri.userInfo == null &&
            uri.port == -1 &&
            uri.query == null &&
            uri.fragment == null &&
            uri.path.startsWith(RELEASE_PATH_PREFIX) &&
            uri.path.endsWith("/app-release.apk")
    }.getOrDefault(false)

    fun isValidApkSize(value: Long, maxBytes: Long): Boolean = value in 1L..maxBytes

    fun normalizeSha256(value: String): String? {
        val normalized = value.removePrefix("sha256:").lowercase()
        return normalized.takeIf { it.matches(Regex("[0-9a-f]{64}")) }
    }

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
        return digest.digest().joinToString("") { "%02x".format(it) }
    }
}
