package com.manekdm13.jarvis

import android.content.Context
import android.content.SharedPreferences
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class AppUpdaterRecoveryTest {
    private val context: Context
        get() = InstrumentationRegistry.getInstrumentation().targetContext

    @Test
    fun enqueueBeforeIdPersistenceCrashWindowIsRecoveredByDurableToken() = withOfflineOnlyState {
        val update = sampleUpdate()
        val recoveryToken = "crash-window-token-123"
        val recoveredDownloadId = 8101L
        val cancelledIds = mutableListOf<Long>()

        assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
        assertTrue(AppUpdater.trackPendingDownloadToken(context, recoveryToken))

        val unresolved = AppUpdater.cancelPending(
            context = context,
            cancelDownload = { id ->
                cancelledIds += id
                id == recoveredDownloadId
            },
            findPendingDownloads = { tokens ->
                assertEquals(setOf(recoveryToken), tokens)
                mapOf(recoveryToken to setOf(recoveredDownloadId))
            },
            isCompletedDownload = { false }
        )

        assertTrue("The recovered DownloadManager row must be cancelled.", unresolved.isEmpty())
        assertEquals(listOf(recoveredDownloadId), cancelledIds)
        assertTrue(AppUpdater.trackedDownloadIds(context).isEmpty())
        assertTrue(AppUpdater.pendingDownloadTokens(context).isEmpty())
        assertEquals(null, AppUpdater.readPendingUpdateDescriptor(context))
    }

    @Test
    fun completedDownloadIsRetainedForInstallerRetryInOfflineOnly() = withOfflineOnlyState {
        val update = sampleUpdate()
        val completedDownloadId = 8102L
        var cancellationAttempted = false

        assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
        assertTrue(AppUpdater.trackDownloadId(context, completedDownloadId))

        val unresolved = AppUpdater.cancelPending(
            context = context,
            cancelDownload = {
                cancellationAttempted = true
                false
            },
            findPendingDownloads = { emptyMap() },
            isCompletedDownload = { it == completedDownloadId }
        )

        assertTrue(unresolved.isEmpty())
        assertTrue("Completed transfers do not consume network and must remain reusable.", !cancellationAttempted)
        assertEquals(setOf(completedDownloadId), AppUpdater.trackedDownloadIds(context))
        assertEquals(update, AppUpdater.readPendingUpdateDescriptor(context))
    }

    @Test
    fun tokenScanFailureStillCancelsKnownRowsAndRetainsTheToken() = withOfflineOnlyState {
        val update = sampleUpdate()
        val recoveryToken = "provider-unavailable-token-789"
        val knownDownloadId = 8104L
        val cancelledIds = mutableListOf<Long>()

        assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
        assertTrue(AppUpdater.trackPendingDownloadToken(context, recoveryToken))
        assertTrue(AppUpdater.trackDownloadId(context, knownDownloadId))

        val error = runCatching {
            AppUpdater.cancelPending(
                context = context,
                cancelDownload = { id ->
                    cancelledIds += id
                    true
                },
                findPendingDownloads = { throw IllegalStateException("Download provider unavailable") },
                isCompletedDownload = { false }
            )
        }.exceptionOrNull()

        assertTrue("A token-only recovery failure must be surfaced.", error is IllegalStateException)
        assertEquals(listOf(knownDownloadId), cancelledIds)
        assertTrue(AppUpdater.trackedDownloadIds(context).isEmpty())
        assertEquals(setOf(recoveryToken), AppUpdater.pendingDownloadTokens(context))
        assertEquals(update, AppUpdater.readPendingUpdateDescriptor(context))
    }

    @Test
    fun failedCancellationKeepsTokenOnlyRecoveryHandle() = withOfflineOnlyState {
        val update = sampleUpdate()
        val recoveryToken = "failed-cancel-token-456"
        val recoveredDownloadId = 8103L

        assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
        assertTrue(AppUpdater.trackPendingDownloadToken(context, recoveryToken))

        val unresolved = AppUpdater.cancelPending(
            context = context,
            cancelDownload = { false },
            findPendingDownloads = { tokens ->
                assertEquals(setOf(recoveryToken), tokens)
                mapOf(recoveryToken to setOf(recoveredDownloadId))
            },
            isCompletedDownload = { false }
        )

        assertEquals(setOf(recoveredDownloadId), unresolved)
        assertTrue(AppUpdater.trackedDownloadIds(context).isEmpty())
        assertEquals(setOf(recoveryToken), AppUpdater.pendingDownloadTokens(context))
        assertEquals(update, AppUpdater.readPendingUpdateDescriptor(context))
    }

    private fun sampleUpdate() = JarvisUpdate(
        versionName = "1.2.3",
        apkUrl = "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v1.2.3/JARVIS-Android.apk",
        sha256 = "a".repeat(64),
        expectedBytes = 1024L
    )

    private fun withOfflineOnlyState(block: () -> Unit) {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val downloadPreferences = context.getSharedPreferences(
            "jarvis_update_downloads",
            Context.MODE_PRIVATE
        )
        val previousModeValues = snapshot(modePreferences)
        val previousDownloadValues = snapshot(downloadPreferences)
        try {
            assertTrue(downloadPreferences.edit().clear().commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            block()
        } finally {
            restore(downloadPreferences, previousDownloadValues)
            restore(modePreferences, previousModeValues)
        }
    }

    private fun snapshot(preferences: SharedPreferences): Map<String, Any> =
        preferences.all.mapValues { (_, value) ->
            if (value is Set<*>) value.filterIsInstance<String>().toSet() else checkNotNull(value)
        }

    private fun restore(preferences: SharedPreferences, values: Map<String, Any>) {
        val editor = preferences.edit().clear()
        values.forEach { (key, value) ->
            when (value) {
                is String -> editor.putString(key, value)
                is Boolean -> editor.putBoolean(key, value)
                is Int -> editor.putInt(key, value)
                is Long -> editor.putLong(key, value)
                is Float -> editor.putFloat(key, value)
                is Set<*> -> editor.putStringSet(key, value.filterIsInstance<String>().toSet())
                else -> error("Unsupported SharedPreferences value type: ${value::class.java.name}")
            }
        }
        assertTrue("Test preferences must be restored.", editor.commit())
    }
}
