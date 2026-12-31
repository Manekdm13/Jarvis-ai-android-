package com.manekdm13.jarvis

import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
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
import java.io.ByteArrayOutputStream
import java.io.File
import java.net.HttpURLConnection
import java.net.URI
import java.net.URL
import java.security.MessageDigest

data class JarvisUpdate(
    val versionName: String,
    val apkUrl: String,
    val sha256: String,
    val sizeBytes: Long
)

object AppUpdater {
    private const val RELEASE_API =
        "https://api.github.com/repos/Manekdm13/Jarvis-ai-android-/releases/latest"
    private const val MAX_RELEASE_METADATA_BYTES = 256 * 1024
    private const val MAX_APK_BYTES = 250L * 1024 * 1024
    private const val MAX_DOWNLOAD_POLLS = 600

    suspend fun check(context: Context): JarvisUpdate? = withContext(Dispatchers.IO) {
        requireOnlineAiEnabled(context)
        val connection = AiNetworkConnections.registry.open(
            connectionFactory = { URL(RELEASE_API).openConnection() as HttpURLConnection },
            ensureAllowed = { requireOnlineAiEnabled(context) },
            configure = {
                it.requestMethod = "GET"
                it.instanceFollowRedirects = false
                it.connectTimeout = 12_000
                it.readTimeout = 12_000
                it.setRequestProperty("Accept", "application/vnd.github+json")
                it.setRequestProperty("X-GitHub-Api-Version", "2022-11-28")
            }
        )
        try {
            if (connection.responseCode !in 200..299) return@withContext null
            val bytes = connection.inputStream.use { input ->
                val output = ByteArrayOutputStream()
                val buffer = ByteArray(8 * 1024)
                var total = 0
                while (true) {
                    currentCoroutineContext().ensureActive()
                    val count = input.read(buffer)
                    if (count < 0) break
                    total += count
                    require(total <= MAX_RELEASE_METADATA_BYTES) {
                        "GitHub release metadata exceeded the permitted size."
                    }
                    output.write(buffer, 0, count)
                }
                output.toByteArray()
            }
            // Do not surface release metadata if Offline-only was selected while
            // the bounded HTTP response was being read.
            requireOnlineAiEnabled(context)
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
                if (digest == null ||
                    !AppUpdateSecurity.isTrustedReleaseUrl(url, version) ||
                    !AppUpdateSecurity.isValidApkSize(sizeBytes, MAX_APK_BYTES)
                ) return@withContext null
                return@withContext JarvisUpdate(version, url, digest, sizeBytes)
            }
            null
        } finally {
            AiNetworkConnections.registry.release(connection)
        }
    }

    suspend fun downloadAndInstall(context: Context, update: JarvisUpdate) =
        withContext(Dispatchers.IO) {
            requireOnlineAiEnabled(context)
            require(AppUpdateSecurity.isValidVersion(update.versionName)) {
                "Update version is invalid."
            }
            require(AppUpdateSecurity.isTrustedReleaseUrl(update.apkUrl, update.versionName)) {
                "Update URL is not the exact official JARVIS GitHub release asset."
            }
            val expectedDigest = AppUpdateSecurity.normalizeSha256(update.sha256)
                ?: throw IllegalArgumentException("Update has no valid SHA-256 digest.")
            require(AppUpdateSecurity.isValidApkSize(update.sizeBytes, MAX_APK_BYTES)) {
                "Update APK size is outside the permitted range."
            }

            val downloadsDirectory = context.getExternalFilesDir(Environment.DIRECTORY_DOWNLOADS)
                ?: throw IllegalStateException("JARVIS update storage is unavailable.")
            val destination = File(downloadsDirectory, "jarvis-update-${update.versionName}.apk")
            check(destination.parentFile?.exists() == true || destination.parentFile?.mkdirs() == true) {
                "JARVIS could not create its private update directory."
            }
            if (destination.exists()) {
                check(destination.delete()) { "A previous unverified update file could not be removed." }
            }

            val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            val request = DownloadManager.Request(Uri.parse(update.apkUrl))
                .setTitle("JARVIS update ${update.versionName}")
                .setDescription("Downloading the latest JARVIS update")
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setAllowedOverRoaming(false)
                .setDestinationInExternalFilesDir(
                    context,
                    Environment.DIRECTORY_DOWNLOADS,
                    destination.name
                )
            val downloadId = manager.enqueue(request)
            val modePreferences = context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
            val offlineModeCancelled = java.util.concurrent.atomic.AtomicBoolean(false)
            val modeListener = android.content.SharedPreferences.OnSharedPreferenceChangeListener { prefs, key ->
                if (key == "ai_mode" && !AiNetworkPolicy.isOnlineAiAllowed(prefs.getString("ai_mode", "AUTO"))) {
                    offlineModeCancelled.set(true)
                    runCatching { manager.remove(downloadId) }
                }
            }
            modePreferences.registerOnSharedPreferenceChangeListener(modeListener)
            try {
                requireOnlineAiEnabled(context)
                var completedUri: Uri? = null
                for (attempt in 0 until MAX_DOWNLOAD_POLLS) {
                    currentCoroutineContext().ensureActive()
                    check(!offlineModeCancelled.get()) {
                        "Offline-only mode was enabled. The JARVIS update download was cancelled."
                    }
                    requireOnlineAiEnabled(context)
                    manager.query(DownloadManager.Query().setFilterById(downloadId))?.use { cursor ->
                        if (cursor.moveToFirst()) {
                            when (cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))) {
                                DownloadManager.STATUS_SUCCESSFUL ->
                                    completedUri = manager.getUriForDownloadedFile(downloadId)
                                        ?: throw IllegalStateException("Android completed the update but returned no installer URI.")
                                DownloadManager.STATUS_FAILED ->
                                    throw IllegalStateException(
                                        "Android failed to download the JARVIS update (reason " +
                                            "${cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_REASON))})."
                                    )
                            }
                        } else {
                            throw IllegalStateException("Android no longer has the JARVIS update download record.")
                        }
                    } ?: throw IllegalStateException("Android's download service did not return a status.")
                    if (completedUri != null) break
                    delay(500)
                }

                val apkUri = completedUri
                    ?: throw IllegalStateException("The JARVIS update download timed out.")
                check(!offlineModeCancelled.get()) {
                    "Offline-only mode was enabled. The JARVIS update was cancelled before installation."
                }
                requireOnlineAiEnabled(context)
                check(destination.isFile && destination.length() == update.sizeBytes) {
                    "Downloaded update APK size does not match GitHub release metadata."
                }
                check(AppUpdateSecurity.sha256(destination) == expectedDigest) {
                    "Downloaded update failed its published SHA-256 integrity check."
                }
                verifyApkIdentityAndSigner(context, destination, update.versionName)

                withContext(Dispatchers.Main) {
                    // Close the race where Offline-only is selected while hashing or
                    // inspecting the APK after the download has already completed.
                    check(!offlineModeCancelled.get()) {
                        "Offline-only mode was enabled. JARVIS cancelled the update before opening the installer."
                    }
                    requireOnlineAiEnabled(context)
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
            } finally {
                modePreferences.unregisterOnSharedPreferenceChangeListener(modeListener)
            }
        }

    private fun verifyApkIdentityAndSigner(context: Context, apk: File, expectedVersion: String) {
        val packageManager = context.packageManager
        val archiveInfo = getPackageInfo(packageManager, apk.absolutePath, isArchive = true)
            ?: throw IllegalStateException("Downloaded file is not a readable Android APK.")
        val installedInfo = getPackageInfo(packageManager, context.packageName, isArchive = false)
            ?: throw IllegalStateException("The installed JARVIS package identity could not be read.")

        require(archiveInfo.packageName == context.packageName) {
            "Downloaded APK has an unexpected Android package identity."
        }
        require(archiveInfo.versionName == expectedVersion) {
            "Downloaded APK version does not match GitHub release metadata."
        }
        val archiveVersionCode = if (Build.VERSION.SDK_INT >= 28) {
            archiveInfo.longVersionCode
        } else {
            @Suppress("DEPRECATION")
            archiveInfo.versionCode.toLong()
        }
        val installedVersionCode = if (Build.VERSION.SDK_INT >= 28) {
            installedInfo.longVersionCode
        } else {
            @Suppress("DEPRECATION")
            installedInfo.versionCode.toLong()
        }
        require(archiveVersionCode > installedVersionCode) {
            "Downloaded APK version code is not newer than the installed JARVIS version."
        }
        val archiveSigners = signerDigests(archiveInfo)
        val installedSigners = signerDigests(installedInfo)
        require(archiveSigners.size == 1 && installedSigners.size == 1) {
            "JARVIS requires exactly one verified signing identity for both installed and downloaded APKs."
        }

        val signerContinuity = if (Build.VERSION.SDK_INT >= 28) {
            val archiveHistory = installedCertificateHistory(archiveInfo)
            val installedCurrent = signerDigests(installedInfo)
            archiveSigners == installedCurrent ||
                (archiveHistory.isNotEmpty() && installedCurrent.all { it in archiveHistory })
        } else {
            archiveSigners == installedSigners
        }
        require(signerContinuity) {
            "Downloaded APK is not signed by the installed JARVIS release identity. " +
                "A clean install may be required after a signing-key replacement."
        }
    }

    private fun getPackageInfo(
        packageManager: PackageManager,
        value: String,
        isArchive: Boolean
    ): PackageInfo? {
        return if (isArchive) {
            if (Build.VERSION.SDK_INT >= 33) {
                packageManager.getPackageArchiveInfo(
                    value,
                    PackageManager.PackageInfoFlags.of(PackageManager.GET_SIGNING_CERTIFICATES.toLong())
                )
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageArchiveInfo(
                    value,
                    if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
                    else PackageManager.GET_SIGNATURES
                )
            }
        } else {
            if (Build.VERSION.SDK_INT >= 33) {
                packageManager.getPackageInfo(
                    value,
                    PackageManager.PackageInfoFlags.of(PackageManager.GET_SIGNING_CERTIFICATES.toLong())
                )
            } else {
                @Suppress("DEPRECATION")
                packageManager.getPackageInfo(
                    value,
                    if (Build.VERSION.SDK_INT >= 28) PackageManager.GET_SIGNING_CERTIFICATES
                    else PackageManager.GET_SIGNATURES
                )
            }
        }
    }

    private fun signerDigests(info: PackageInfo): Set<String> {
        val signatures = if (Build.VERSION.SDK_INT >= 28) {
            info.signingInfo?.apkContentsSigners
        } else {
            @Suppress("DEPRECATION")
            info.signatures
        }
        return signatures.orEmpty().map { signature ->
            MessageDigest.getInstance("SHA-256").digest(signature.toByteArray())
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        }.toSet()
    }

    private fun installedCertificateHistory(info: PackageInfo): Set<String> {
        if (Build.VERSION.SDK_INT < 28) return emptySet()
        return info.signingInfo?.signingCertificateHistory.orEmpty().map { signature ->
            MessageDigest.getInstance("SHA-256").digest(signature.toByteArray())
                .joinToString("") { "%02x".format(it.toInt() and 0xff) }
        }.toSet()
    }

    private fun requireOnlineAiEnabled(context: Context) {
        val mode = context.applicationContext
            .getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
            .getString("ai_mode", "AUTO")
        AiNetworkPolicy.requireOnlineAiEnabled(mode)
    }

    private fun compareVersions(first: String, second: String): Int {
        val a = first.split(".").map { it.toInt() }
        val b = second.split(".").map { it.toIntOrNull() ?: 0 }
        for (index in 0 until maxOf(a.size, b.size)) {
            val difference = a.getOrElse(index) { 0 }.compareTo(b.getOrElse(index) { 0 })
            if (difference != 0) return difference
        }
        return 0
    }
}

internal object AppUpdateSecurity {
    private const val RELEASE_PATH_PREFIX =
        "/Manekdm13/Jarvis-ai-android-/releases/download/"

    fun isValidVersion(value: String): Boolean {
        val parts = value.split(".")
        if (parts.size != 3) return false
        val major = parts[0].toIntOrNull() ?: return false
        val minor = parts[1].toIntOrNull() ?: return false
        val patch = parts[2].toIntOrNull() ?: return false
        return parts.all { it.matches(Regex("0|[1-9][0-9]*")) } &&
            major in 0..9_999 && minor in 0..99 && patch in 0..99
    }

    fun isTrustedReleaseUrl(value: String, version: String): Boolean = runCatching {
        val uri = URI(value)
        uri.scheme.equals("https", ignoreCase = true) &&
            uri.host.equals("github.com", ignoreCase = true) &&
            uri.userInfo == null &&
            uri.port == -1 &&
            uri.query == null &&
            uri.fragment == null &&
            uri.path == RELEASE_PATH_PREFIX + "v" + version + "/app-release.apk"
    }.getOrDefault(false)

    fun isValidApkSize(value: Long, maxBytes: Long): Boolean = value in 1L..maxBytes

    fun normalizeSha256(value: String): String? {
        val normalized = value.removePrefix("sha256:").lowercase()
        return normalized.takeIf { it.matches(Regex("[0-9a-f]{64}")) }
    }

    suspend fun sha256(file: File): String = withContext(Dispatchers.IO) {
        val coroutineContext = currentCoroutineContext()
        val digest = MessageDigest.getInstance("SHA-256")
        file.inputStream().buffered().use { input ->
            val buffer = ByteArray(64 * 1024)
            while (true) {
                coroutineContext.ensureActive()
                val count = input.read(buffer)
                if (count < 0) break
                digest.update(buffer, 0, count)
            }
        }
        digest.digest().joinToString("") { "%02x".format(it.toInt() and 0xff) }
    }
}
