package com.manekdm13.jarvis

import androidx.test.ext.junit.runners.AndroidJUnit4
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.async
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith
import java.io.IOException
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

@RunWith(AndroidJUnit4::class)
class JarvisAiModePreferencesTest {
    private class BlockingResponseConnection(url: URL) : HttpURLConnection(url) {
        val responseReadStarted = CountDownLatch(1)
        private val disconnected = CountDownLatch(1)
        @Volatile var wasDisconnected = false
            private set

        override fun connect() {
            connected = true
        }

        override fun disconnect() {
            wasDisconnected = true
            connected = false
            disconnected.countDown()
        }

        override fun usingProxy(): Boolean = false

        override fun getResponseCode(): Int {
            responseReadStarted.countDown()
            if (!disconnected.await(5, TimeUnit.SECONDS)) {
                throw IOException("Gateway response read did not unblock after Worker cancellation.")
            }
            throw IOException("Gateway socket was disconnected by its owning Worker.")
        }
    }

    @Test
    fun firstInstallDefaultsToOfflineOnlyAndNetworkRequiresExplicitOptIn() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = preferences.all[JarvisAiModePreferences.MODE_KEY] as? String
        try {
            assertTrue(preferences.edit().remove(JarvisAiModePreferences.MODE_KEY).commit())
            assertEquals(AiMode.OFFLINE_ONLY, JarvisAiModePreferences.current(context))
            assertFalse(JarvisAiModePreferences.allowsNetwork(context))

            // Cloud use remains available only after an explicit owner selection.
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            assertEquals(AiMode.AUTO, JarvisAiModePreferences.current(context))
            assertTrue(JarvisAiModePreferences.allowsNetwork(context))
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun cancellingWorkerJobDisconnectsItsBlockedGatewayResponseRead() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val cancellationJob = Job()
        val connection = BlockingResponseConnection(URL("https://gateway.example.invalid/v1/chat"))
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val request = async(Dispatchers.IO) {
                try {
                    JarvisAiModePreferences.connectAdmittedNetworkRequest(
                        context,
                        "Worker gateway request",
                        connection,
                        cancellationJob
                    )
                    Result.success(connection.responseCode)
                } catch (error: IOException) {
                    // A disconnected response read is the expected socket-level
                    // cancellation signal. Return it as data so this child does
                    // not cancel the surrounding runBlocking test scope.
                    Result.failure<Int>(error)
                } finally {
                    JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
                }
            }

            assertTrue(
                "The fake gateway never entered its blocked response read.",
                connection.responseReadStarted.await(3, TimeUnit.SECONDS)
            )
            cancellationJob.cancel(CancellationException("WorkManager stopped this task."))
            assertTrue(
                "Worker cancellation did not disconnect its own gateway socket.",
                connection.wasDisconnected
            )
            val admissionError = runCatching {
                JarvisAiModePreferences.requireNetworkRequestAdmitted(
                    context,
                    "Worker gateway request",
                    connection
                )
            }.exceptionOrNull()
            assertTrue(
                "A cancelled request must lose admission before a resumed caller can write its body.",
                admissionError is IllegalStateException
            )
            assertTrue(
                admissionError?.message.orEmpty().contains("no longer has an active network admission")
            )
            val failure = request.await().exceptionOrNull()
            assertTrue("The blocked response read must abort after cancellation.", failure is IOException)
        } finally {
            cancellationJob.cancel()
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun offlineOnlyIsAPersistedNoNetworkBoundaryForScheduler() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val prefs = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = prefs.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertEquals(AiMode.OFFLINE_ONLY, JarvisAiModePreferences.current(context))
            assertTrue(JarvisAiModePreferences.isOfflineOnly(context))
            assertFalse(JarvisAiModePreferences.allowsNetwork(context))

            val networkError = runCatching {
                JarvisAiModePreferences.requireNetworkAllowed(context, "test network operation")
            }.exceptionOrNull()
            assertTrue(networkError is IllegalStateException)
            assertTrue(networkError?.message.orEmpty().contains("Offline-only"))

            // Scheduler checks the policy before asking WorkManager to enqueue anything.
            val enqueueError = runCatching {
                JarvisTaskScheduler.enqueue(context, "offline-policy-test")
            }.exceptionOrNull()
            assertTrue(enqueueError is IllegalStateException)
            assertTrue(enqueueError?.message.orEmpty().contains("Offline-only"))
        } finally {
            val editor = prefs.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }
    @Test
    fun everyGatewayAndPairingNetworkEntryPointIsBlockedBeforeIoInOfflineOnly() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val prefs = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = prefs.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            AiGatewayClient.configure(context)
            val gateway = "https://example.invalid"
            val pairing = JarvisDevicePairingClient(context)

            val attempts = listOf<() -> Unit>(
                { AiGatewayClient.checkHealth(gateway) },
                { AiGatewayClient.chat(gateway, "hello", "") },
                { AiGatewayClient.runWebAgent(gateway, "https://example.invalid", "read only") },
                { AiGatewayClient.synthesizeSpeech(gateway, "hello") },
                { AiGatewayClient.getCanonicalMissionStatus(gateway, "mission-1") },
                {
                    AiGatewayClient.createCanonicalMission(
                        gateway,
                        JarvisSelfImprovementMission(
                            id = "offline-mode-test",
                            goal = "Verify Offline-only blocking",
                            approvedByUser = true,
                            createdAtMillis = 1L,
                            expiresAtMillis = 10_000L
                        )
                    )
                },
                { AiGatewayClient.executeOwnerApprovedAction(gateway, org.json.JSONObject()) },
                { pairing.pair(gateway, "test-device", "x".repeat(40)) },
                { pairing.pairDedicatedHost(gateway, "test-host", "x".repeat(40)) },
                { pairing.dedicatedHostReadiness(gateway) },
                {
                    pairing.dispatchDedicatedHost(
                        gateway,
                        "offline-mode-test",
                        org.json.JSONObject(),
                        JarvisSelfImprovementMissionStore(context)
                    )
                },
                { pairing.dispatch(gateway, org.json.JSONObject()) },
                { pairing.taskStatus(gateway, "task-1") },
                { pairing.reconcilePendingDispatches(gateway) },
                { pairing.reconcilePendingDedicatedHostDispatches(gateway) }
            )

            attempts.forEachIndexed { index, attempt ->
                val error = runCatching { attempt() }.exceptionOrNull()
                assertTrue("Network entry point $index should be blocked by Offline-only", error is IllegalStateException)
                assertTrue("Network entry point $index should explain Offline-only", error?.message.orEmpty().contains("Offline-only"))
            }
        } finally {
            val editor = prefs.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun offlinePauseReturnsApprovedRunningTasksToPlannedAndClearsTheirLease() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val engine = JarvisTaskEngine(context)
        val task = engine.create("Send a message to the client")
        try {
            assertTrue(engine.updateStatus(task.id, JarvisTaskStatus.WAITING_FOR_APPROVAL) != null)
            val approved = engine.approveForExecution(task.id)
            assertTrue(approved?.approvalGranted == true)

            val lease = engine.claimExecutionLease(task.id, ownerId = "offline-pause-test")
            assertFalse(lease.isNullOrBlank())
            val active = engine.load().single { it.id == task.id }
            assertTrue(active.executionLeaseUntilMillis > 0L)
            assertEquals(lease, active.executionLeaseToken)

            val pausedIds = engine.pauseInProgressForOffline()
            assertTrue(pausedIds.contains(task.id))
            val paused = engine.load().single { it.id == task.id }
            assertEquals(JarvisTaskStatus.PLANNED, paused.status)
            assertFalse(paused.approvalGranted)
            assertEquals(0L, paused.executionLeaseUntilMillis)
            assertEquals(null, paused.executionLeaseToken)
            assertEquals(null, paused.executionLeaseOwnerId)
            assertTrue(paused.notes.contains("Offline-only"))
        } finally {
            engine.delete(task.id)
        }
    }

    @Test
    fun unknownPersistedAiModeFailsClosedToOfflineOnly() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            assertTrue(preferences.edit().putString(JarvisAiModePreferences.MODE_KEY, "UNRECOGNIZED_MODE").commit())
            assertEquals(AiMode.OFFLINE_ONLY, JarvisAiModePreferences.current(context))
            assertFalse(JarvisAiModePreferences.allowsNetwork(context))
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun unreadableAiModePreferenceFailsClosedToOfflineOnly() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            assertTrue(preferences.edit().putInt(JarvisAiModePreferences.MODE_KEY, 123).commit())
            assertEquals(AiMode.OFFLINE_ONLY, JarvisAiModePreferences.current(context))
            assertFalse(JarvisAiModePreferences.allowsNetwork(context))
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun offlineOnlyCancelsPersistedUpdaterDownloadsAndRetainsFailedCancellations() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", android.content.Context.MODE_PRIVATE)
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", null)?.toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", null)?.toSet()
        val cancelled = mutableListOf<Long>()
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(downloadPreferences.edit()
                .remove("active_download_ids")
                .remove("pending_download_tokens")
                .commit())
            assertTrue(AppUpdater.trackDownloadId(context, 701L))
            assertTrue(AppUpdater.trackDownloadId(context, 702L))

            val remaining = AppUpdater.cancelPending(context, cancelDownload = { id ->
                cancelled.add(id)
                id != 701L
            })
            assertEquals(setOf(701L, 702L), cancelled.toSet())
            assertEquals(setOf(701L), remaining)
            assertEquals(setOf(701L), AppUpdater.trackedDownloadIds(context))

            val retryRemaining = AppUpdater.cancelPending(context, cancelDownload = { id ->
                cancelled.add(id)
                true
            })
            assertTrue(retryRemaining.isEmpty())
            assertTrue(AppUpdater.trackedDownloadIds(context).isEmpty())
            assertEquals(setOf(701L, 702L), cancelled.toSet())
        } finally {
            val editor = modePreferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
            val downloadEditor = downloadPreferences.edit()
            if (previousIds == null) downloadEditor.remove("active_download_ids")
            else downloadEditor.putStringSet("active_download_ids", previousIds)
            if (previousTokens == null) downloadEditor.remove("pending_download_tokens")
            else downloadEditor.putStringSet("pending_download_tokens", previousTokens)
            downloadEditor.commit()
        }
    }

    @Test
    fun offlineOnlyDoesNotForgetUpdaterDownloadWhenCancellationReturnsFalse() {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", android.content.Context.MODE_PRIVATE)
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", null)?.toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", null)?.toSet()
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(downloadPreferences.edit()
                .putStringSet("active_download_ids", setOf("703"))
                .remove("pending_download_tokens")
                .commit())
            val remaining = AppUpdater.cancelPending(context, cancelDownload = { false })
            assertEquals(setOf(703L), remaining)
            assertEquals(setOf(703L), AppUpdater.trackedDownloadIds(context))
        } finally {
            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
            val downloadEditor = downloadPreferences.edit()
            if (previousIds == null) downloadEditor.remove("active_download_ids")
            else downloadEditor.putStringSet("active_download_ids", previousIds)
            if (previousTokens == null) downloadEditor.remove("pending_download_tokens")
            else downloadEditor.putStringSet("pending_download_tokens", previousTokens)
            downloadEditor.commit()
        }
    }

    @Test
    fun offlineOnlyBlocksAppUpdateCheckAndDownloadBeforeNetworkOrInstall() = runBlocking {
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val prefs = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            android.content.Context.MODE_PRIVATE
        )
        val previous = prefs.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            val update = JarvisUpdate("99.99.99", "https://example.invalid/jarvis.apk")

            val checkError = runCatching { AppUpdater.check(context) }.exceptionOrNull()
            assertTrue(checkError is IllegalStateException)
            assertTrue(checkError?.message.orEmpty().contains("Offline-only"))

            val downloadError = runCatching {
                AppUpdater.downloadAndInstall(context, update)
            }.exceptionOrNull()
            assertTrue(downloadError is IllegalStateException)
            assertTrue(downloadError?.message.orEmpty().contains("Offline-only"))
        } finally {
            val editor = prefs.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

}
