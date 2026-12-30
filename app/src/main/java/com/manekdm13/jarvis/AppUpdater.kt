package com.manekdm13.jarvis

import android.app.DownloadManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInfo
import android.content.pm.PackageManager
import android.os.Build
import android.net.Uri
import androidx.core.content.FileProvider
import android.os.Environment
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.InputStream
import java.io.OutputStream
import java.net.HttpURLConnection
import java.nio.ByteBuffer
import java.nio.charset.CodingErrorAction
import java.net.URI
import java.net.URL
import java.security.MessageDigest
import java.util.UUID

data class JarvisUpdate(val versionName: String, val apkUrl: String, val sha256: String = "", val expectedBytes: Long = -1L)

object AppUpdater {
    private const val RELEASE_API =
        "https://api.github.com/repos/Manekdm13/Jarvis-ai-android-/releases/latest"

    suspend fun check(context: Context): JarvisUpdate? = withContext(Dispatchers.IO) {
        val operationJob = currentCoroutineContext()[Job]
            ?: error("JARVIS update check has no cancellation owner.")
        JarvisAiModePreferences.requireNetworkAllowed(context, "Application update checks")
        val connection = (URL(RELEASE_API).openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 12_000
            readTimeout = 12_000
            setRequestProperty("Accept", "application/vnd.github+json")
            setRequestProperty("X-GitHub-Api-Version", "2022-11-28")
        }
        try {
            JarvisAiModePreferences.connectAdmittedNetworkRequest(
                context,
                "Application update checks",
                connection,
                operationJob
            )
            JarvisAiModePreferences.requireNetworkRequestAdmitted(context, "Application update checks", connection)
            operationJob.ensureActive()
            if (connection.responseCode !in 200..299) return@withContext null
            val release = JSONObject(readBoundedUpdateMetadata(connection.inputStream, MAX_RELEASE_METADATA_BYTES))
            val version = release.optString("tag_name").removePrefix("v")
            if (!isSafeVersionName(version)) return@withContext null
            val assets = release.optJSONArray("assets") ?: return@withContext null
            var apkUrl: String? = null
            var apkSha256: String? = null
            var apkSize = -1L
            for (index in 0 until assets.length()) {
                val asset = assets.getJSONObject(index)
                if (asset.optString("name").endsWith(".apk", ignoreCase = true)) {
                    val candidateUrl = asset.optString("browser_download_url")
                    val candidateDigest = asset.optString("digest")
                    val candidateSize = asset.optLong("size", -1L)
                    if (isSafeReleaseDigest(candidateDigest) &&
                        candidateSize in 1L..MAX_UPDATE_APK_BYTES &&
                        isTrustedReleaseAssetUrl(candidateUrl, version)
                    ) {
                        apkUrl = candidateUrl
                        apkSha256 = candidateDigest.substringAfter(":").lowercase()
                        apkSize = candidateSize
                        break
                    }
                }
            }
            operationJob.ensureActive()
            if (apkUrl.isNullOrBlank() || apkSha256.isNullOrBlank() || apkSize <= 0L ||
                compareVersions(version, BuildConfig.VERSION_NAME) <= 0
            ) {
                null
            } else {
                check(isTrustedReleaseAssetUrl(apkUrl, version)) {
                    "The latest GitHub release points to an APK outside JARVIS's official release asset path."
                }
                operationJob.ensureActive()
                JarvisUpdate(version, apkUrl, apkSha256, apkSize)
            }
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    suspend fun downloadAndInstall(context: Context, update: JarvisUpdate) =
        withContext(Dispatchers.IO) {
            val operationJob = currentCoroutineContext()[Job]
                ?: error("JARVIS update operation has no cancellation owner.")
            JarvisAiModePreferences.requireNetworkAllowed(context, "Application update downloads")
            require(isSafeVersionName(update.versionName)) {
                "The update version contains characters that are unsafe for an update filename."
            }
            require(isTrustedReleaseAssetUrl(update.apkUrl, update.versionName)) {
                "JARVIS updates must use an APK asset from the official GitHub repository release path."
            }
            require(isSafeReleaseDigest("sha256:" + update.sha256) &&
                update.expectedBytes in 1L..MAX_UPDATE_APK_BYTES
            ) {
                "The GitHub release did not provide a valid pinned APK SHA-256 and size."
            }
            val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            // Reuse the exact owner-requested transfer after process death. The
            // persisted descriptor binds a DownloadManager row to this release URL,
            // digest, version and size; mismatched transfers are never adopted.
            val downloadId = prepareOrReuseDownload(context, manager, update)

            var downloadTerminal = false
            var downloadedApkVerified = false
            try {
                // Close the race where Offline-only is selected between the initial
                // policy check and DownloadManager accepting the request.
                JarvisAiModePreferences.requireNetworkAllowed(context, "Application update downloads")
                var completedUri: Uri? = null
                for (attempt in 0 until 600) {
                    JarvisAiModePreferences.requireNetworkAllowed(context, "Application update downloads")
                    val query = DownloadManager.Query().setFilterById(downloadId)
                    manager.query(query)?.use { cursor ->
                        if (cursor.moveToFirst()) {
                            when (cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))) {
                                DownloadManager.STATUS_SUCCESSFUL -> {
                                    downloadTerminal = true
                                    completedUri = manager.getUriForDownloadedFile(downloadId)
                                }
                                DownloadManager.STATUS_FAILED -> {
                                    downloadTerminal = true
                                    throw IllegalStateException("Android could not download the update.")
                                }
                            }
                        }
                    }
                    if (completedUri != null) break
                    delay(500)
                }
                val apkUri = completedUri ?: throw IllegalStateException("The update download timed out.")
                // DownloadManager follows redirects itself. Before handing its content
                // URI to Android's installer, independently copy and inspect the bytes:
                // package identity, exact version, increasing versionCode and signing
                // lineage must all match the currently installed JARVIS package.
                val verifiedApkUri = verifyDownloadedApk(
                    context,
                    apkUri,
                    update.versionName,
                    update.sha256,
                    update.expectedBytes,
                    operationJob
                )
                operationJob.ensureActive()
                downloadedApkVerified = true
                JarvisAiModePreferences.requireNetworkAllowed(context, "Application update installation")
                withContext(Dispatchers.Main) {
                    operationJob.ensureActive()
                    JarvisAiModePreferences.requireNetworkAllowed(context, "Application update installation")
                    val installIntent = Intent(Intent.ACTION_VIEW).apply {
                        setDataAndType(verifiedApkUri, "application/vnd.android.package-archive")
                        addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                    }
                    context.startActivity(installIntent)
                }
            } catch (error: Throwable) {
                // Retain a completed, verified transfer when the installer handoff
                // fails or Offline-only wins the race, so the owner can retry without
                // downloading again. Unverified/incomplete transfers are removed only
                // when Android confirms removal.
                if (!downloadedApkVerified) {
                    // A terminal status does not prove the provider deleted the row.
                    // Keep the durable ID unless removal succeeds or a follow-up query
                    // confirms that the row is already gone.
                    downloadTerminal = removeDownloadAndConfirmGone(
                        remove = { manager.remove(downloadId) },
                        queryStatus = { queryDownloadStatus(manager, downloadId) }
                    )
                }
                throw error
            } finally {
                // Keep a verified completed transfer until the installed app version
                // proves Android accepted the update. The owner may cancel the installer
                // UI and retry later; startup reconciliation removes it after upgrade.
                if (downloadTerminal && !downloadedApkVerified) {
                    forgetDownloadId(context, downloadId)
                }
            }
        }

    /**
     * A successful installer launch does not prove the owner accepted the install.
     * Keep the completed DownloadManager row until the new app version actually
     * starts; if the owner cancels Android Installer, the existing APK remains reusable.
     */
    internal fun reconcileInstalledUpdate(context: Context) = synchronized(DOWNLOAD_LOCK) {
        val descriptor = readPendingUpdateDescriptor(context) ?: return@synchronized
        if (compareVersions(BuildConfig.VERSION_NAME, descriptor.versionName) < 0) return@synchronized
        val tokens = pendingDownloadTokens(context)
        val recovered = findDownloadsByRecoveryToken(context, tokens)
        val ids = trackedDownloadIds(context) + recovered.values.flatten()
        val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
        val unresolved = ids.filterNot { removeDownloadAndConfirm(manager, it) }
        if (unresolved.isNotEmpty()) {
            android.util.Log.w("JARVIS", "Installed update is active but stale DownloadManager rows could not be removed: $unresolved")
            return@synchronized
        }
        val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
        check(
            preferences.edit()
                .remove(PENDING_UPDATE_KEY)
                .putStringSet(DOWNLOAD_IDS_KEY, emptySet())
                .putStringSet(DOWNLOAD_TOKENS_KEY, emptySet())
                .commit()
        ) { "Could not clear updater recovery metadata after the installed version was confirmed." }
        // The installer has replaced the old package only when this process runs
        // with the newer BuildConfig version. Its verified APK copies are now stale.
        File(context.applicationContext.filesDir, "verified-updates").deleteRecursively()
    }

    private fun prepareOrReuseDownload(
        context: Context,
        manager: DownloadManager,
        update: JarvisUpdate
    ): Long = synchronized(DOWNLOAD_LOCK) {
        JarvisAiModePreferences.withNetworkAllowed(context, "Application update downloads") {
            val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
            val descriptorMatches = readPendingUpdateDescriptor(context) == update
            val tokens = pendingDownloadTokens(context)
            val recovered = findDownloadsByRecoveryToken(context, tokens)
            val candidates = trackedDownloadIds(context) + recovered.values.flatten()

            if (descriptorMatches) {
                val reusable = selectReusableDownloadId(candidates) { id -> queryDownloadStatus(manager, id) }
                if (reusable != null) {
                    val staleIds = candidates - reusable
                    val unresolved = staleIds.filterNot { removeDownloadAndConfirm(manager, it) }
                    check(unresolved.isEmpty()) { "A previous JARVIS update transfer could not be safely reconciled: $unresolved" }
                    check(
                        preferences.edit()
                            .putStringSet(DOWNLOAD_IDS_KEY, setOf(reusable.toString()))
                            .putStringSet(DOWNLOAD_TOKENS_KEY, emptySet())
                            .commit()
                    ) { "Could not persist the recovered JARVIS update download ID." }
                    return@withNetworkAllowed reusable
                }
            }

            // A mismatched, missing or failed transfer must be cleaned before a
            // replacement starts. Unique destinations prevent file collisions if
            // Android retains an older terminal download row.
            val unresolved = candidates.filterNot { removeDownloadAndConfirm(manager, it) }
            check(unresolved.isEmpty()) {
                "A previous JARVIS update transfer is still active or could not be inspected: $unresolved"
            }
            check(
                preferences.edit()
                    .remove(PENDING_UPDATE_KEY)
                    .putStringSet(DOWNLOAD_IDS_KEY, emptySet())
                    .putStringSet(DOWNLOAD_TOKENS_KEY, emptySet())
                    .commit()
            ) { "Could not clear stale JARVIS update recovery metadata." }

            val recoveryToken = UUID.randomUUID().toString()
            check(persistPendingUpdateDescriptor(context, update)) {
                "Could not persist the JARVIS update descriptor; no download was started."
            }
            check(trackPendingDownloadToken(context, recoveryToken)) {
                "Could not persist the JARVIS update recovery token; no download was started."
            }
            val request = DownloadManager.Request(Uri.parse(update.apkUrl))
                .setTitle("JARVIS update ${update.versionName} [JARVIS_TOKEN:$recoveryToken]")
                .setDescription("Downloading the latest JARVIS update")
                .setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED)
                .setDestinationInExternalFilesDir(
                    context,
                    Environment.DIRECTORY_DOWNLOADS,
                    "jarvis-update-${update.versionName}-$recoveryToken.apk"
                )
            val id = manager.enqueue(request)
            check(trackDownloadId(context, id, recoveryToken)) {
                manager.remove(id)
                "Could not persist the JARVIS update download ID; the download was cancelled."
            }
            id
        }
    }

    private fun queryDownloadStatus(manager: DownloadManager, id: Long): Int? {
        val cursor = manager.query(DownloadManager.Query().setFilterById(id))
            ?: error("Android could not inspect JARVIS update download $id.")
        return cursor.use { result ->
            if (!result.moveToFirst()) null
            else result.getInt(result.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))
        }
    }

    internal fun removeDownloadAndConfirmGone(
        remove: () -> Int,
        queryStatus: () -> Int?
    ): Boolean {
        val removed = try {
            remove()
        } catch (_: Exception) {
            // A transient provider exception may still be reconciled by a read.
            0
        }
        if (removed > 0) return true
        // Only a successful query returning null proves that the provider row is
        // gone. A query exception is not evidence of deletion: keep the recovery
        // handle so a later startup can retry cleanup.
        return try {
            queryStatus() == null
        } catch (_: Exception) {
            false
        }
    }

    private fun removeDownloadAndConfirm(manager: DownloadManager, id: Long): Boolean {
        if (manager.remove(id) > 0) return true
        return when (queryDownloadStatus(manager, id)) {
            null, DownloadManager.STATUS_SUCCESSFUL, DownloadManager.STATUS_FAILED -> true
            else -> false
        }
    }

    internal fun selectReusableDownloadId(
        candidateIds: Set<Long>,
        statusForId: (Long) -> Int?
    ): Long? = candidateIds.sorted().firstOrNull { id ->
        statusForId(id) in setOf(
            DownloadManager.STATUS_PENDING,
            DownloadManager.STATUS_RUNNING,
            DownloadManager.STATUS_PAUSED,
            DownloadManager.STATUS_SUCCESSFUL
        )
    }

    internal fun persistPendingUpdateDescriptor(context: Context, update: JarvisUpdate): Boolean {
        require(isSafeVersionName(update.versionName))
        require(isTrustedReleaseAssetUrl(update.apkUrl, update.versionName))
        require(isSafeReleaseDigest("sha256:" + update.sha256))
        require(update.expectedBytes in 1L..MAX_UPDATE_APK_BYTES)
        val value = JSONObject()
            .put("version", update.versionName)
            .put("url", update.apkUrl)
            .put("sha256", update.sha256.lowercase())
            .put("bytes", update.expectedBytes)
            .toString()
        return context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
            .edit().putString(PENDING_UPDATE_KEY, value).commit()
    }

    internal fun readPendingUpdateDescriptor(context: Context): JarvisUpdate? {
        val raw = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
            .getString(PENDING_UPDATE_KEY, null) ?: return null
        return runCatching {
            val value = JSONObject(raw)
            JarvisUpdate(
                versionName = value.getString("version"),
                apkUrl = value.getString("url"),
                sha256 = value.getString("sha256"),
                expectedBytes = value.getLong("bytes")
            ).also { update ->
                require(isSafeVersionName(update.versionName))
                require(isTrustedReleaseAssetUrl(update.apkUrl, update.versionName))
                require(isSafeReleaseDigest("sha256:" + update.sha256))
                require(update.expectedBytes in 1L..MAX_UPDATE_APK_BYTES)
            }
        }.getOrNull()
    }

    /**
     * Cancel every app-updater transfer, including the enqueue-before-ID-persist
     * crash window. A recovery token is committed before enqueue and embedded in
     * the DownloadManager title; after process death we can query our own rows and
     * recover the numeric ID without touching another app's downloads.
     *
     * Both callbacks are injectable so instrumentation can test crash recovery
     * without starting real external downloads.
     */
    internal fun cancelPending(
        context: Context,
        cancelDownload: (Long) -> Boolean = { id ->
            val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
            val removed = manager.remove(id) > 0
            if (removed) {
                true
            } else {
                // A zero removal count is not automatically success: the transfer may
                // still be active. Only forget it when the provider confirms the row
                // is gone or already terminal.
                manager.query(DownloadManager.Query().setFilterById(id))?.use { cursor ->
                    if (!cursor.moveToFirst()) {
                        true
                    } else {
                        val status = cursor.getInt(cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_STATUS))
                        status == DownloadManager.STATUS_SUCCESSFUL || status == DownloadManager.STATUS_FAILED
                    }
                } ?: false
            }
        },
        findPendingDownloads: (Set<String>) -> Map<String, Set<Long>> = { tokens ->
            findDownloadsByRecoveryToken(context, tokens)
        },
        isCompletedDownload: (Long) -> Boolean = { id ->
            queryDownloadStatus(
                context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager,
                id
            ) == DownloadManager.STATUS_SUCCESSFUL
        }
    ): Set<Long> {
        check(JarvisAiModePreferences.isOfflineOnly(context)) {
            "Pending updater downloads may only be cancelled through the Offline-only boundary."
        }
        val tokens = synchronized(DOWNLOAD_LOCK) { pendingDownloadTokens(context) }
        // If querying DownloadManager fails, keep every token so a later startup
        // can retry. Never silently discard the only recovery handle.
        var recoveryScanError: Exception? = null
        val recovered: Map<String, Set<Long>> = if (tokens.isEmpty()) {
            emptyMap()
        } else {
            try {
                findPendingDownloads(tokens)
            } catch (error: Exception) {
                // Continue cancelling numeric IDs that were persisted successfully.
                // Keep every token when the provider scan is unavailable; it may be
                // the only handle for an enqueue that preceded process death.
                recoveryScanError = error
                emptyMap()
            }
        }
        val ids = synchronized(DOWNLOAD_LOCK) {
            trackedDownloadIds(context) + recovered.values.flatten()
        }
        // A completed transfer may be needed if the owner cancels Android's installer
        // UI. Preserve it. More importantly, an unavailable provider query is UNKNOWN,
        // not proof that the transfer is incomplete: never remove an artifact whose
        // completion state could not be inspected.
        val completionById = ids.associateWith { id ->
            try {
                isCompletedDownload(id)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                null
            }
        }
        val retainedCompleted = completionById.filterValues { it == true }.keys
        val uninspectable = completionById.filterValues { it == null }.keys
        val protectedIds = retainedCompleted + uninspectable
        val cancelled = mutableSetOf<Long>()
        ids.filterNot { it in protectedIds }.forEach { id ->
            val removed = try {
                cancelDownload(id)
            } catch (cancelled: CancellationException) {
                throw cancelled
            } catch (_: Exception) {
                false
            }
            if (removed) cancelled += id
        }
        synchronized(DOWNLOAD_LOCK) {
            val remainingIds = trackedDownloadIds(context) - cancelled + protectedIds
            val clearedTokens = if (recoveryScanError == null) {
                tokens.filter { token ->
                    val recoveredIds = recovered[token].orEmpty()
                    recoveredIds.isEmpty() || recoveredIds.all { it in cancelled || it in retainedCompleted }
                }.toSet()
            } else {
                emptySet()
            }
            val remainingTokens = pendingDownloadTokens(context) - clearedTokens
            val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
            val editor = preferences.edit()
                .putStringSet(DOWNLOAD_IDS_KEY, remainingIds.map { it.toString() }.toSet())
                .putStringSet(DOWNLOAD_TOKENS_KEY, remainingTokens)
            if (remainingIds.isEmpty() && remainingTokens.isEmpty()) editor.remove(PENDING_UPDATE_KEY)
            check(editor.commit()) {
                "Could not persist the remaining JARVIS updater downloads after cancellation."
            }
        }
        recoveryScanError?.let { error ->
            throw IllegalStateException(
                "Known updater downloads were reconciled, but token-only recovery could not be inspected. " +
                    "Its durable recovery token was retained; retry when Android DownloadManager is available.",
                error
            )
        }
        return ids - cancelled - retainedCompleted
    }

    private fun findDownloadsByRecoveryToken(
        context: Context,
        tokens: Set<String>
    ): Map<String, Set<Long>> {
        if (tokens.isEmpty()) return emptyMap()
        val manager = context.getSystemService(Context.DOWNLOAD_SERVICE) as DownloadManager
        val matches = tokens.associateWith { mutableSetOf<Long>() }
        manager.query(DownloadManager.Query())?.use { cursor ->
            val idColumn = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_ID)
            val titleColumn = cursor.getColumnIndexOrThrow(DownloadManager.COLUMN_TITLE)
            while (cursor.moveToNext()) {
                val id = cursor.getLong(idColumn)
                val title = cursor.getString(titleColumn).orEmpty()
                tokens.forEach { token ->
                    if (title.contains("[JARVIS_TOKEN:$token]")) matches[token]?.add(id)
                }
            }
        } ?: error("Android could not inspect pending JARVIS updater downloads.")
        return matches.mapValues { (_, ids) -> ids.toSet() }
    }

    internal fun trackedDownloadIds(context: Context): Set<Long> {
        val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
        return preferences.getStringSet(DOWNLOAD_IDS_KEY, emptySet())
            .orEmpty()
            .mapNotNull { it.toLongOrNull() }
            .toSet()
    }

    internal fun pendingDownloadTokens(context: Context): Set<String> {
        val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
        return preferences.getStringSet(DOWNLOAD_TOKENS_KEY, emptySet()).orEmpty().toSet()
    }

    internal fun trackPendingDownloadToken(context: Context, token: String): Boolean = synchronized(DOWNLOAD_LOCK) {
        require(token.isNotBlank())
        val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
        preferences.edit().putStringSet(DOWNLOAD_TOKENS_KEY, pendingDownloadTokens(context) + token).commit()
    }

    internal fun trackDownloadId(context: Context, id: Long, recoveryToken: String? = null): Boolean =
        synchronized(DOWNLOAD_LOCK) {
            val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
            val updatedIds = trackedDownloadIds(context) + id
            val editor = preferences.edit()
                .putStringSet(DOWNLOAD_IDS_KEY, updatedIds.map { it.toString() }.toSet())
            if (recoveryToken != null) {
                editor.putStringSet(DOWNLOAD_TOKENS_KEY, pendingDownloadTokens(context) - recoveryToken)
            }
            editor.commit()
        }

    private fun forgetDownloadId(context: Context, id: Long) = synchronized(DOWNLOAD_LOCK) {
        val preferences = context.applicationContext.getSharedPreferences(DOWNLOAD_PREFERENCES, Context.MODE_PRIVATE)
        val updated = trackedDownloadIds(context) - id
        val editor = preferences.edit()
            .putStringSet(DOWNLOAD_IDS_KEY, updated.map { it.toString() }.toSet())
        if (updated.isEmpty() && pendingDownloadTokens(context).isEmpty()) editor.remove(PENDING_UPDATE_KEY)
        check(editor.commit()) {
            "Could not clear the completed JARVIS update download ID."
        }
    }


    private fun verifyDownloadedApk(
        context: Context,
        apkUri: Uri,
        expectedVersionName: String,
        expectedSha256: String,
        expectedBytes: Long,
        operationJob: Job
    ): Uri {
        val verifiedDirectory = File(context.filesDir, "verified-updates")
        check(verifiedDirectory.mkdirs() || verifiedDirectory.isDirectory) {
            "Could not create JARVIS's private verified-update cache."
        }
        val validationCopy = File.createTempFile("jarvis-update-", ".tmp", verifiedDirectory)
        return try {
            val input = context.contentResolver.openInputStream(apkUri)
                ?: throw IllegalStateException("Android could not read the downloaded JARVIS APK.")
            val copied = input.use { source ->
                FileOutputStream(validationCopy).use { destination ->
                    val result = copyAndDigestApk(
                        source,
                        destination,
                        expectedBytes,
                        operationJob
                    )
                    destination.fd.sync()
                    result
                }
            }
            val totalBytes = copied.byteCount
            check(totalBytes == expectedBytes && validationCopy.length() == expectedBytes) {
                "The downloaded JARVIS APK size does not match the GitHub release metadata."
            }
            val actualSha256 = copied.sha256
            check(actualSha256.equals(expectedSha256, ignoreCase = true)) {
                "The downloaded JARVIS APK SHA-256 does not match the GitHub release metadata."
            }

            val packageManager = context.packageManager
            val flags = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
                PackageManager.GET_SIGNING_CERTIFICATES
            } else {
                @Suppress("DEPRECATION")
                PackageManager.GET_SIGNATURES
            }
            val archive = packageManager.getPackageArchiveInfo(validationCopy.absolutePath, flags)
                ?: throw IllegalStateException("The downloaded file is not a valid Android APK.")
            check(archive.packageName == BuildConfig.APPLICATION_ID) {
                "The downloaded APK is for a different Android application."
            }
            check(archive.versionName == expectedVersionName) {
                "The downloaded APK version does not match the GitHub release tag."
            }
            val installed = packageManager.getPackageInfo(BuildConfig.APPLICATION_ID, flags)
            check(archive.versionCode > installed.versionCode) {
                "The downloaded APK does not have a newer Android version code."
            }
            verifySigningContinuity(installed, archive)
            operationJob.ensureActive()

            // Move the exact bytes that were hashed and inspected into app-private
            // cache, then share only this copy with Android. The DownloadManager URI
            // itself is never handed to the installer.
            val verifiedCopy = File(
                verifiedDirectory,
                "jarvis-update-" + expectedVersionName + "-" + UUID.randomUUID() + ".apk"
            )
            check(validationCopy.renameTo(verifiedCopy)) {
                "Could not preserve the verified APK for Android's installer."
            }
            try {
                operationJob.ensureActive()
                val installerUri = FileProvider.getUriForFile(
                    context,
                    BuildConfig.APPLICATION_ID + ".fileprovider",
                    verifiedCopy
                )
                operationJob.ensureActive()
                installerUri
            } catch (error: Throwable) {
                // Cancellation or URI-provider failure before handoff must not
                // strand a private full-sized APK copy.
                runCatching { verifiedCopy.delete() }
                throw error
            }
        } finally {
            validationCopy.delete()
        }
    }

    internal data class ApkCopyDigest(val byteCount: Long, val sha256: String)

    /**
     * Copy and hash in bounded chunks, observing the owning update coroutine's
     * cancellation before every read. A cancelled verification never promotes
     * its temporary APK copy to an installer-visible file.
     */
    internal fun copyAndDigestApk(
        source: InputStream,
        destination: OutputStream,
        expectedBytes: Long,
        operationJob: Job
    ): ApkCopyDigest {
        require(expectedBytes in 1L..MAX_UPDATE_APK_BYTES) {
            "The expected APK size is outside JARVIS's bounded update limit."
        }
        val digest = MessageDigest.getInstance("SHA-256")
        var totalBytes = 0L
        val buffer = ByteArray(64 * 1024)
        while (true) {
            operationJob.ensureActive()
            val read = source.read(buffer)
            if (read < 0) break
            if (read == 0) continue
            totalBytes += read
            check(totalBytes <= expectedBytes && totalBytes <= MAX_UPDATE_APK_BYTES) {
                "The downloaded APK exceeds the size pinned in the GitHub release metadata."
            }
            digest.update(buffer, 0, read)
            destination.write(buffer, 0, read)
        }
        operationJob.ensureActive()
        return ApkCopyDigest(
            byteCount = totalBytes,
            sha256 = digest.digest().joinToString("") { byte -> "%02x".format(byte) }
        )
    }

    @Suppress("DEPRECATION")
    private fun verifySigningContinuity(installed: PackageInfo, archive: PackageInfo) {
        val isCompatible = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) {
            val installedSigning = installed.signingInfo
                ?: throw IllegalStateException("The installed JARVIS signing identity is unavailable.")
            val archiveSigning = archive.signingInfo
                ?: throw IllegalStateException("The downloaded APK signing identity is unavailable.")
            val installedCurrent = installedSigning.apkContentsSigners.map(::certificateSha256).toSet()
            val archiveCurrent = archiveSigning.apkContentsSigners.map(::certificateSha256).toSet()
            if (installedSigning.hasMultipleSigners()) {
                // Multiple-signer packages cannot use the single-signer rotation lineage.
                archiveSigning.hasMultipleSigners() && installedCurrent == archiveCurrent
            } else {
                // A single-signer update may rotate its signing key only when the new
                // APK's verified lineage includes the currently installed signer.
                !archiveSigning.hasMultipleSigners() &&
                    installedCurrent.size == 1 &&
                    archiveSigning.signingCertificateHistory
                        .map(::certificateSha256).toSet().containsAll(installedCurrent)
            }
        } else {
            val installedSigners = installed.signatures
                ?: throw IllegalStateException("The installed JARVIS signing identity is unavailable.")
            val archiveSigners = archive.signatures
                ?: throw IllegalStateException("The downloaded APK signing identity is unavailable.")
            installedSigners.map(::certificateSha256).toSet() ==
                archiveSigners.map(::certificateSha256).toSet()
        }
        check(isCompatible) {
            "The downloaded APK is not signed by the installed JARVIS signing identity or its valid rotation lineage."
        }
    }

    private fun certificateSha256(signature: android.content.pm.Signature): String =
        MessageDigest.getInstance("SHA-256")
            .digest(signature.toByteArray())
            .joinToString("") { byte -> "%02x".format(byte) }

    internal fun readBoundedUpdateMetadata(input: InputStream, maxBytes: Int = MAX_RELEASE_METADATA_BYTES): String {
        require(maxBytes > 0) { "The update metadata size limit must be positive." }
        val output = ByteArrayOutputStream(minOf(maxBytes, 4096))
        input.use { stream ->
            val buffer = ByteArray(8192)
            var total = 0
            while (true) {
                val read = stream.read(buffer)
                if (read < 0) break
                if (read == 0) continue
                if (read > maxBytes - total) {
                    throw IllegalStateException("GitHub release metadata exceeded the $maxBytes-byte safety limit.")
                }
                output.write(buffer, 0, read)
                total += read
            }
        }
        return try {
            Charsets.UTF_8.newDecoder()
                .onMalformedInput(CodingErrorAction.REPORT)
                .onUnmappableCharacter(CodingErrorAction.REPORT)
                .decode(ByteBuffer.wrap(output.toByteArray()))
                .toString()
        } catch (error: Exception) {
            throw IllegalStateException("GitHub release metadata was not valid UTF-8.", error)
        }
    }

    internal fun isSafeReleaseDigest(value: String): Boolean =
        value.matches(Regex("sha256:[0-9a-fA-F]{64}"))

    internal fun isSafeVersionName(version: String): Boolean {
        val match = Regex(
            """^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"""
        ).matchEntire(version) ?: return false
        if ((1..3).any { match.groupValues[it].toLongOrNull() == null }) return false
        val prerelease = match.groupValues[4]
        return prerelease.isEmpty() || prerelease.split('.').none { identifier ->
            identifier.length > 1 && identifier.all { it in '0'..'9' } && identifier.startsWith('0')
        }
    }

    internal fun isTrustedReleaseAssetUrl(value: String, expectedVersionName: String? = null): Boolean = runCatching {
        val uri = URI(value)
        val rawPath = uri.rawPath ?: return@runCatching false
        val match = Regex(
            "^/Manekdm13/Jarvis-ai-android-/releases/download/(v?)([0-9]+(?:\\.[0-9]+){1,3}(?:-[A-Za-z0-9][A-Za-z0-9.-]{0,31})?(?:\\+[A-Za-z0-9][A-Za-z0-9.-]{0,31})?)/([A-Za-z0-9][A-Za-z0-9._+-]{0,127}\\.apk)$",
            RegexOption.IGNORE_CASE
        ).matchEntire(rawPath) ?: return@runCatching false
        val assetVersion = match.groupValues[2]
        uri.scheme.equals("https", ignoreCase = true) &&
            uri.host.equals("github.com", ignoreCase = true) &&
            uri.rawUserInfo == null &&
            (uri.port == -1 || uri.port == 443) &&
            uri.rawQuery == null &&
            uri.rawFragment == null &&
            (expectedVersionName == null || assetVersion == expectedVersionName)
    }.getOrDefault(false)

    private const val MAX_RELEASE_METADATA_BYTES = 1_048_576
    private const val MAX_UPDATE_APK_BYTES = 512L * 1024L * 1024L
    private const val DOWNLOAD_PREFERENCES = "jarvis_update_downloads"
    private const val DOWNLOAD_IDS_KEY = "active_download_ids"
    private const val DOWNLOAD_TOKENS_KEY = "pending_download_tokens"
    private const val PENDING_UPDATE_KEY = "pending_update_descriptor"
    private val DOWNLOAD_LOCK = Any()

    internal fun compareVersions(first: String, second: String): Int {
        fun parts(value: String): Pair<List<Long>, String?> {
            val withoutBuild = value.substringBefore('+')
            val coreAndPre = withoutBuild.split('-', limit = 2)
            val core = coreAndPre[0].split('.').map { segment ->
                segment.toLongOrNull() ?: throw IllegalArgumentException("Invalid release version.")
            }
            return core to coreAndPre.getOrNull(1)
        }

        val (firstCore, firstPre) = parts(first)
        val (secondCore, secondPre) = parts(second)
        for (index in 0 until maxOf(firstCore.size, secondCore.size)) {
            val difference = firstCore.getOrElse(index) { 0L }
                .compareTo(secondCore.getOrElse(index) { 0L })
            if (difference != 0) return difference
        }
        if (firstPre == null && secondPre == null) return 0
        if (firstPre == null) return 1
        if (secondPre == null) return -1

        val firstIdentifiers = firstPre.split('.')
        val secondIdentifiers = secondPre.split('.')
        for (index in 0 until maxOf(firstIdentifiers.size, secondIdentifiers.size)) {
            if (index >= firstIdentifiers.size) return -1
            if (index >= secondIdentifiers.size) return 1
            val a = firstIdentifiers[index]
            val b = secondIdentifiers[index]
            if (a == b) continue
            val aIsNumeric = a.all { it in '0'..'9' }
            val bIsNumeric = b.all { it in '0'..'9' }
            if (aIsNumeric && bIsNumeric) {
                val lengthOrder = a.length.compareTo(b.length)
                return if (lengthOrder != 0) lengthOrder else a.compareTo(b)
            }
            if (aIsNumeric) return -1
            if (bIsNumeric) return 1
            return a.compareTo(b)
        }
        return 0
    }
}
