package com.manekdm13.jarvis

import android.content.Context
import androidx.core.content.FileProvider
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisOfflineNetworkBoundaryTest {
    private val context: Context
        get() = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext

    @Test
    fun gatewayPairingAndUpdateApisRejectOfflineModeBeforeNetworkAccess() = runBlocking {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            AiGatewayClient.configure(context)

            assertOfflineBlocked { AiGatewayClient.checkHealth("not-a-url") }
            assertOfflineBlocked { AiGatewayClient.chat("not-a-url", "hello", "") }
            assertOfflineBlocked { AiGatewayClient.synthesizeSpeech("not-a-url", "hello") }
            assertOfflineBlocked { AiGatewayClient.runWebAgent("not-a-url", "https://example.com", "read the page") }
            assertOfflineBlocked { AiGatewayClient.getCanonicalMissionStatus("not-a-url", "mission-1") }
            assertOfflineBlocked { AiGatewayClient.executeOwnerApprovedAction("not-a-url", JSONObject()) }

            val pairing = JarvisDevicePairingClient(context)
            assertOfflineBlocked { pairing.pair("not-a-url", "device-1", "000000") }
            assertOfflineBlocked { pairing.pairDedicatedHost("not-a-url", "host-1", "000000") }
            assertOfflineBlocked { pairing.reconcilePendingDispatches("not-a-url") }
            assertOfflineBlocked { pairing.reconcilePendingDedicatedHostDispatches("not-a-url") }

            assertOfflineBlocked { AppUpdater.check(context) }
            assertOfflineBlocked {
                AppUpdater.downloadAndInstall(
                    context,
                    JarvisUpdate("99.0.0", "https://example.com/update.apk")
                )
            }
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }


    @Test
    fun offlineModeSwitchDoesNotWaitForAndCancelsAnInFlightSocketConnect() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val connectEntered = CountDownLatch(1)
        val releaseConnect = CountDownLatch(1)
        val disconnectCalled = CountDownLatch(1)
        val modeSaveFinished = CountDownLatch(1)
        val workerFailure = java.util.concurrent.atomic.AtomicReference<Throwable?>(null)
        val connection = BlockingConnectConnection(
            URL("https://example.invalid/"),
            connectEntered,
            releaseConnect,
            disconnectCalled
        )
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val requestThread = Thread {
                try {
                    JarvisAiModePreferences.connectAdmittedNetworkRequest(
                        context,
                        "Gateway request",
                        connection
                    )
                } catch (error: Throwable) {
                    workerFailure.set(error)
                }
            }
            requestThread.start()
            assertTrue("The simulated socket connect did not start.", connectEntered.await(5, TimeUnit.SECONDS))

            val modeSwitchThread = Thread {
                try {
                    JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                } finally {
                    modeSaveFinished.countDown()
                }
            }
            modeSwitchThread.start()

            assertTrue(
                "Offline-only mode waited for blocking socket connection establishment.",
                modeSaveFinished.await(2, TimeUnit.SECONDS)
            )
            assertTrue(
                "Offline-only did not disconnect the admitted socket.",
                disconnectCalled.await(1, TimeUnit.SECONDS)
            )
            requestThread.join(5_000)
            modeSwitchThread.join(5_000)
            assertTrue("The cancelled request thread did not finish.", !requestThread.isAlive)
            val failure = workerFailure.get()
            assertTrue(
                "The cancelled request was not rejected before returning to its caller: $failure",
                failure is IllegalStateException && failure.message.orEmpty().contains("no longer has an active network admission")
            )
        } finally {
            releaseConnect.countDown()
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    private class BlockingConnectConnection(
        url: URL,
        private val connectEntered: CountDownLatch,
        private val releaseConnect: CountDownLatch,
        private val disconnectCalled: CountDownLatch
    ) : HttpURLConnection(url) {
        override fun connect() {
            connectEntered.countDown()
            check(releaseConnect.await(5, TimeUnit.SECONDS)) {
                "Test did not release the simulated socket connection."
            }
            if (disconnectCalled.count > 0L) connected = true
        }

        override fun disconnect() {
            connected = false
            disconnectCalled.countDown()
            releaseConnect.countDown()
        }

        override fun usingProxy(): Boolean = false
    }

    @Test
    fun offlineModeSwitchDoesNotWaitForAnAdmittedGatewayResponse() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val connectEntered = CountDownLatch(1)
        val responseEntered = CountDownLatch(1)
        val releaseResponse = CountDownLatch(1)
        val disconnectCalled = CountDownLatch(1)
        val modeSaveFinished = CountDownLatch(1)
        val workerFailure = java.util.concurrent.atomic.AtomicReference<Throwable?>(null)
        val connection = BlockingResponseConnection(
            URL("https://example.invalid/"),
            connectEntered,
            responseEntered,
            releaseResponse,
            disconnectCalled
        )
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val requestThread = Thread {
                try {
                    JarvisAiModePreferences.connectAdmittedNetworkRequest(
                        context,
                        "Gateway request",
                        connection
                    )
                    // Simulate a slow remote server after the socket is established.
                    connection.responseCode
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                }
            }
            requestThread.start()
            assertTrue("Socket admission did not connect.", connectEntered.await(5, TimeUnit.SECONDS))
            assertFalse(
                "JARVIS-admitted HTTP requests must not automatically follow redirects.",
                connection.instanceFollowRedirects
            )
            assertTrue("The simulated response did not start.", responseEntered.await(5, TimeUnit.SECONDS))

            val modeSwitchThread = Thread {
                try {
                    JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                } finally {
                    modeSaveFinished.countDown()
                }
            }
            modeSwitchThread.start()

            assertTrue(
                "Offline-only mode waited for a remote response after socket admission.",
                modeSaveFinished.await(2, TimeUnit.SECONDS)
            )
            assertTrue(
                "Offline-only did not disconnect the in-flight gateway response.",
                disconnectCalled.await(1, TimeUnit.SECONDS)
            )
            val revokedLease = runCatching {
                JarvisAiModePreferences.requireNetworkRequestAdmitted(
                    context,
                    "Gateway request",
                    connection
                )
            }.exceptionOrNull()
            assertTrue(
                "A revoked request lease was still allowed to perform more network I/O.",
                revokedLease is IllegalStateException && revokedLease.message.orEmpty().contains("no longer has an active network admission")
            )
            requestThread.join(5_000)
            modeSwitchThread.join(5_000)
            assertTrue("The cancelled request thread did not finish.", !requestThread.isAlive)
            val failure = workerFailure.get()
            assertTrue(
                "The disconnected response was not interrupted: $failure",
                failure is IllegalStateException && failure.message.orEmpty().contains("disconnected")
            )
        } finally {
            releaseResponse.countDown()
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    private class BlockingResponseConnection(
        url: URL,
        private val connectEntered: CountDownLatch,
        private val responseEntered: CountDownLatch,
        private val releaseResponse: CountDownLatch,
        private val disconnectCalled: CountDownLatch
    ) : HttpURLConnection(url) {
        @Volatile private var disconnected = false

        override fun connect() {
            connectEntered.countDown()
            connected = true
        }

        override fun getResponseCode(): Int {
            responseEntered.countDown()
            check(releaseResponse.await(5, TimeUnit.SECONDS)) {
                "Test did not release the simulated remote response."
            }
            check(!disconnected) { "The remote response was disconnected by Offline-only mode." }
            return HttpURLConnection.HTTP_OK
        }

        override fun disconnect() {
            disconnected = true
            connected = false
            disconnectCalled.countDown()
            releaseResponse.countDown()
        }

        override fun usingProxy(): Boolean = false
    }

    @Test
    fun offlineModeSwitchWaitsForAnAdmittedGatewayNetworkStartToFinish() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val admissionEntered = CountDownLatch(1)
        val releaseAdmission = CountDownLatch(1)
        val modeSaveFinished = CountDownLatch(1)
        val workerFailure = java.util.concurrent.atomic.AtomicReference<Throwable?>(null)
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val admissionThread = Thread {
                try {
                    JarvisAiModePreferences.withNetworkAllowed(
                        context,
                        "Gateway request admission"
                    ) {
                        admissionEntered.countDown()
                        check(releaseAdmission.await(5, TimeUnit.SECONDS)) {
                            "Test did not release the gateway request admission gate."
                        }
                    }
                } catch (error: Throwable) {
                    workerFailure.set(error)
                }
            }
            admissionThread.start()
            assertTrue("Gateway request admission did not start.", admissionEntered.await(5, TimeUnit.SECONDS))

            val modeSwitchThread = Thread {
                try {
                    JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                } finally {
                    modeSaveFinished.countDown()
                }
            }
            modeSwitchThread.start()

            // The mode change cannot commit while the request-admission critical
            // section is open. Once it commits, later admissions must be rejected.
            assertTrue(
                "Offline-only mode changed while gateway request admission was still open.",
                !modeSaveFinished.await(150, TimeUnit.MILLISECONDS)
            )
            releaseAdmission.countDown()
            admissionThread.join(5_000)
            modeSwitchThread.join(5_000)
            assertTrue("Mode switch did not finish.", modeSaveFinished.await(1, TimeUnit.SECONDS))
            workerFailure.get()?.let { throw AssertionError("Concurrency test worker failed.", it) }

            val rejected = runCatching {
                JarvisAiModePreferences.withNetworkAllowed(context, "Updater admission") { true }
            }.exceptionOrNull()
            assertTrue(
                "A new gateway request admission was allowed after Offline-only committed.",
                rejected is IllegalStateException && rejected.message.orEmpty().contains("Offline-only")
            )
        } finally {
            releaseAdmission.countDown()
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun offlineModeSwitchSerializesBackgroundWorkEnqueueAndRejectsLaterScheduling() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val enqueueEntered = CountDownLatch(1)
        val releaseEnqueue = CountDownLatch(1)
        val modeSaveFinished = CountDownLatch(1)
        val workerFailure = java.util.concurrent.atomic.AtomicReference<Throwable?>(null)
        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val enqueueThread = Thread {
                try {
                    JarvisTaskScheduler.enqueueWithNetworkAdmission(context) {
                        enqueueEntered.countDown()
                        check(releaseEnqueue.await(5, TimeUnit.SECONDS)) {
                            "Test did not release the background enqueue admission."
                        }
                    }
                } catch (error: Throwable) {
                    workerFailure.set(error)
                }
            }
            enqueueThread.start()
            assertTrue("Background enqueue admission did not start.", enqueueEntered.await(5, TimeUnit.SECONDS))

            val modeSwitchThread = Thread {
                try {
                    JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                } finally {
                    modeSaveFinished.countDown()
                }
            }
            modeSwitchThread.start()

            assertTrue(
                "Offline-only committed before the admitted WorkManager enqueue finished.",
                !modeSaveFinished.await(150, TimeUnit.MILLISECONDS)
            )
            releaseEnqueue.countDown()
            enqueueThread.join(5_000)
            modeSwitchThread.join(5_000)
            assertTrue("Offline-only mode switch did not finish.", modeSaveFinished.await(1, TimeUnit.SECONDS))
            workerFailure.get()?.let { throw AssertionError("Background enqueue concurrency test failed.", it) }

            var enqueueCalled = false
            val rejected = runCatching {
                JarvisTaskScheduler.enqueueWithNetworkAdmission(context) {
                    enqueueCalled = true
                }
            }.exceptionOrNull()
            assertTrue(
                "A background WorkManager enqueue was admitted after Offline-only committed.",
                rejected is IllegalStateException && rejected.message.orEmpty().contains("Offline-only")
            )
            assertFalse("Rejected background work reached the WorkManager enqueue side effect.", enqueueCalled)
        } finally {
            releaseEnqueue.countDown()
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
        }
    }

    @Test
    fun offlineCancellationRecoversAnEnqueuedDownloadFromItsPreEnqueueToken() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val token = "crash-recovery-test-${System.nanoTime()}"
        try {
            // Simulate process death after the durable token write but before the
            // caller can persist DownloadManager's numeric ID.
            assertTrue(downloadPreferences.edit()
                .putStringSet("active_download_ids", emptySet())
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(AppUpdater.trackPendingDownloadToken(context, token))

            val cancelledIds = mutableSetOf<Long>()
            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { id ->
                    cancelledIds += id
                    true
                },
                findPendingDownloads = { tokens ->
                    assertTrue(tokens.contains(token))
                    mapOf(token to setOf(987654321L))
                }
            )

            assertTrue(cancelledIds.contains(987654321L))
            assertTrue(remaining.isEmpty())
            assertTrue(AppUpdater.pendingDownloadTokens(context).isEmpty())
        } finally {
            val downloadEditor = downloadPreferences.edit()
                .putStringSet("active_download_ids", previousIds)
                .putStringSet("pending_download_tokens", previousTokens)
            downloadEditor.commit()
            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
        }
    }


    @Test
    fun offlineCancellationRetainsTrackedDownloadWhenProviderDoesNotConfirmRemoval() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val id = 987654322L
        try {
            assertTrue(downloadPreferences.edit()
                .putStringSet("active_download_ids", setOf(id.toString()))
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { _ -> false },
                findPendingDownloads = { emptyMap() }
            )

            assertEquals(setOf(id), remaining)
            assertEquals(setOf(id), AppUpdater.trackedDownloadIds(context))
        } finally {
            downloadPreferences.edit()
                .putStringSet("active_download_ids", previousIds.map { it.toString() }.toSet())
                .putStringSet("pending_download_tokens", previousTokens)
                .commit()
            val editor = modePreferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
        }
    }

    @Test
    fun offlineCancellationDoesNotRemoveUpdateWhenProviderStatusIsUnknown() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val previousDescriptor = downloadPreferences.getString("pending_update_descriptor", null)
        val id = 987654324L
        var removalAttempted = false
        try {
            assertTrue(downloadPreferences.edit()
                .putStringSet("active_download_ids", setOf(id.toString()))
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = {
                    removalAttempted = true
                    true
                },
                findPendingDownloads = { emptyMap() },
                isCompletedDownload = { throw IllegalStateException("Download provider unavailable") }
            )

            assertFalse("JARVIS must not remove a download whose completion state is unknown.", removalAttempted)
            assertEquals(setOf(id), remaining)
            assertEquals(setOf(id), AppUpdater.trackedDownloadIds(context))
        } finally {
            val downloadEditor = downloadPreferences.edit()
                .putStringSet("active_download_ids", previousIds.map { it.toString() }.toSet())
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) downloadEditor.remove("pending_update_descriptor")
            else downloadEditor.putString("pending_update_descriptor", previousDescriptor)
            downloadEditor.commit()

            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
        }
    }

    @Test
    fun offlineCancellationRetainsPreEnqueueTokenWhenRecoveredTransferIsNotConfirmed() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val downloadPreferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = downloadPreferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = downloadPreferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val token = "failed-cancel-recovery-test-${System.nanoTime()}"
        val recoveredId = 987654323L
        try {
            assertTrue(downloadPreferences.edit()
                .putStringSet("active_download_ids", emptySet())
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(AppUpdater.trackPendingDownloadToken(context, token))

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { false },
                findPendingDownloads = { tokens ->
                    assertTrue(tokens.contains(token))
                    mapOf(token to setOf(recoveredId))
                }
            )

            assertEquals(setOf(recoveredId), remaining)
            assertTrue("An unconfirmed cancellation must retain its recovery token",
                AppUpdater.pendingDownloadTokens(context).contains(token))
        } finally {
            downloadPreferences.edit()
                .putStringSet("active_download_ids", previousIds.map { it.toString() }.toSet())
                .putStringSet("pending_download_tokens", previousTokens)
                .commit()
            val editor = modePreferences.edit()
            if (previousMode == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            editor.commit()
        }
    }

    @Test
    fun pendingUpdateDescriptorSurvivesProcessRecreationAndBindsExactArtifactMetadata() {
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previous = preferences.getString("pending_update_descriptor", null)
        val update = JarvisUpdate(
            versionName = "0.3.3",
            apkUrl = "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/app-release.apk",
            sha256 = "a".repeat(64),
            expectedBytes = 123456L
        )
        try {
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
            assertEquals(update, AppUpdater.readPendingUpdateDescriptor(context))

            // A reconstructed descriptor is equal only when every trust-bound field
            // (version, URL, SHA-256 and exact byte size) matches.
            assertEquals(update, JarvisUpdate(
                "0.3.3", update.apkUrl, update.sha256, update.expectedBytes
            ))
            assertFalse(update == update.copy(sha256 = "b".repeat(64)))
            assertFalse(update == update.copy(expectedBytes = update.expectedBytes + 1))
            assertFalse(update == update.copy(versionName = "0.3.4"))
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previous)
            editor.commit()
        }
    }

    @Test
    fun explicitRetrySelectsRunningOrCompletedDownloadAndNeverReusesFailedRows() {
        val statuses = mapOf(
            10L to android.app.DownloadManager.STATUS_FAILED,
            11L to android.app.DownloadManager.STATUS_RUNNING,
            12L to android.app.DownloadManager.STATUS_SUCCESSFUL
        )
        assertEquals(
            11L,
            AppUpdater.selectReusableDownloadId(setOf(10L, 11L)) { statuses[it] }
        )
        assertEquals(
            12L,
            AppUpdater.selectReusableDownloadId(setOf(10L, 12L)) { statuses[it] }
        )
        assertEquals(
            null,
            AppUpdater.selectReusableDownloadId(setOf(10L)) { statuses[it] }
        )
    }

    @Test
    fun aSuccessfulTransferIsReusableAfterProcessDeathUntilOwnerRetriesInstallerFlow() {
        val update = JarvisUpdate(
            versionName = "0.3.3",
            apkUrl = "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/app-release.apk",
            sha256 = "c".repeat(64),
            expectedBytes = 654321L
        )
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousDescriptor = preferences.getString("pending_update_descriptor", null)
        val previousIds = preferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = preferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        try {
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
            assertTrue(preferences.edit()
                .putStringSet("active_download_ids", setOf("7654321"))
                .putStringSet("pending_download_tokens", emptySet())
                .commit())

            // A fresh updater instance sees the durable descriptor and recognizes
            // STATUS_SUCCESSFUL as a reusable artifact. It still must perform the
            // hash/package/signature checks before opening Android's installer.
            val recovered = AppUpdater.readPendingUpdateDescriptor(context)
            assertEquals(update, recovered)
            assertEquals(
                7654321L,
                AppUpdater.selectReusableDownloadId(
                    AppUpdater.trackedDownloadIds(context)
                ) { android.app.DownloadManager.STATUS_SUCCESSFUL }
            )
        } finally {
            val editor = preferences.edit()
                .putStringSet("active_download_ids", previousIds)
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previousDescriptor)
            editor.commit()
        }
    }

    @Test
    fun updateFileProviderSharesOnlyThePrivateVerifiedUpdateCache() {
        val verifiedDirectory = java.io.File(context.filesDir, "verified-updates")
        assertTrue(verifiedDirectory.mkdirs() || verifiedDirectory.isDirectory)
        val verifiedApk = java.io.File(verifiedDirectory, "provider-policy-test.apk")
        val outsideApk = java.io.File(context.filesDir, "unverified-outside-cache.apk")
        try {
            verifiedApk.writeBytes(byteArrayOf(1, 2, 3, 4))
            outsideApk.writeBytes(byteArrayOf(5, 6, 7, 8))
            val uri = FileProvider.getUriForFile(
                context,
                BuildConfig.APPLICATION_ID + ".fileprovider",
                verifiedApk
            )
            assertEquals("content", uri.scheme)
            assertEquals(BuildConfig.APPLICATION_ID + ".fileprovider", uri.authority)
            assertTrue(context.contentResolver.openInputStream(uri)?.use { it.read() == 1 } == true)
            assertTrue("Files outside the verified-update directory must not be shared", runCatching {
                FileProvider.getUriForFile(
                    context,
                    BuildConfig.APPLICATION_ID + ".fileprovider",
                    outsideApk
                )
            }.isFailure)
        } finally {
            verifiedApk.delete()
            outsideApk.delete()
            verifiedDirectory.delete()
        }
    }

    @Test
    fun offlineCancellationClearsUpdateDescriptorOnlyAfterAllTransfersAreConfirmed() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME, Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = preferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = preferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val previousDescriptor = preferences.getString("pending_update_descriptor", null)
        val token = "descriptor-cleanup-test-${System.nanoTime()}"
        val update = JarvisUpdate(
            "0.3.3",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.3.3/app-release.apk",
            "d".repeat(64),
            456789L
        )
        try {
            assertTrue(preferences.edit()
                .putStringSet("active_download_ids", emptySet())
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
            assertTrue(AppUpdater.trackPendingDownloadToken(context, token))

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { true },
                findPendingDownloads = { tokens ->
                    assertTrue(tokens.contains(token))
                    mapOf(token to setOf(987654329L))
                }
            )

            assertTrue(remaining.isEmpty())
            assertEquals(null, AppUpdater.readPendingUpdateDescriptor(context))
            assertTrue(AppUpdater.pendingDownloadTokens(context).isEmpty())
        } finally {
            val editor = preferences.edit()
                .putStringSet("active_download_ids", previousIds.map { it.toString() }.toSet())
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previousDescriptor)
            editor.commit()
            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
        }
    }

    @Test
    fun completedInstallerHandoffIsReconciledOnlyAfterNewVersionStarts() {
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = preferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = preferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val previousDescriptor = preferences.getString("pending_update_descriptor", null)
        val pendingUpdate = JarvisUpdate(
            "99.0.0",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v99.0.0/app-release.apk",
            "e".repeat(64),
            123456L
        )
        val alreadyInstalled = pendingUpdate.copy(
            versionName = "0.1.0",
            apkUrl = "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v0.1.0/app-release.apk"
        )
        val verifiedDirectory = java.io.File(context.filesDir, "verified-updates")
        val verifiedCopy = java.io.File(verifiedDirectory, "verified-update-test.apk")
        try {
            assertTrue(preferences.edit()
                .putStringSet("active_download_ids", emptySet())
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            assertTrue(verifiedDirectory.mkdirs() || verifiedDirectory.isDirectory)
            verifiedCopy.writeBytes(byteArrayOf(1, 2, 3))
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, pendingUpdate))
            AppUpdater.reconcileInstalledUpdate(context)
            assertEquals("A not-yet-installed update must remain recoverable", pendingUpdate,
                AppUpdater.readPendingUpdateDescriptor(context))
            assertTrue("A verified APK must remain available while the old app version is running",
                verifiedCopy.isFile)

            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, alreadyInstalled))
            AppUpdater.reconcileInstalledUpdate(context)
            assertEquals("The old transfer metadata is cleared after the matching/newer app starts",
                null, AppUpdater.readPendingUpdateDescriptor(context))
            assertFalse("Private verified APK copies are removed only after installation is confirmed",
                verifiedDirectory.exists())
        } finally {
            val editor = preferences.edit()
                .putStringSet("active_download_ids", previousIds)
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previousDescriptor)
            editor.commit()
            verifiedCopy.delete()
            verifiedDirectory.delete()
        }
    }

    @Test
    fun offlineCancellationPreservesCompletedVerifiedDownloadForLaterInstallerRetry() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME, Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = preferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = preferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val previousDescriptor = preferences.getString("pending_update_descriptor", null)
        val completedId = 987654330L
        val update = JarvisUpdate(
            "99.0.0",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v99.0.0/app-release.apk",
            "f".repeat(64),
            321654L
        )
        try {
            assertTrue(preferences.edit()
                .putStringSet("active_download_ids", setOf(completedId.toString()))
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { false },
                findPendingDownloads = { emptyMap() },
                isCompletedDownload = { it == completedId }
            )

            assertTrue("A completed transfer is not an active network download", remaining.isEmpty())
            assertEquals(setOf(completedId), AppUpdater.trackedDownloadIds(context))
            assertEquals("A verified completed APK must remain retryable", update,
                AppUpdater.readPendingUpdateDescriptor(context))
        } finally {
            val editor = preferences.edit()
                .putStringSet("active_download_ids", previousIds)
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previousDescriptor)
            editor.commit()
            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
        }
    }

    @Test
    fun offlineCancellationRecoversCompletedTransferFromPreEnqueueTokenAndPersistsItsId() {
        val modePreferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME, Context.MODE_PRIVATE
        )
        val previousMode = modePreferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val preferences = context.getSharedPreferences("jarvis_update_downloads", Context.MODE_PRIVATE)
        val previousIds = preferences.getStringSet("active_download_ids", emptySet()).orEmpty().toSet()
        val previousTokens = preferences.getStringSet("pending_download_tokens", emptySet()).orEmpty().toSet()
        val previousDescriptor = preferences.getString("pending_update_descriptor", null)
        val recoveryToken = "completed-process-death-${System.nanoTime()}"
        val recoveredId = 987654331L
        val update = JarvisUpdate(
            "99.0.0",
            "https://github.com/Manekdm13/Jarvis-ai-android-/releases/download/v99.0.0/app-release.apk",
            "1".repeat(64),
            321655L
        )
        try {
            assertTrue(preferences.edit()
                .putStringSet("active_download_ids", emptySet())
                .putStringSet("pending_download_tokens", emptySet())
                .commit())
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)
            assertTrue(AppUpdater.persistPendingUpdateDescriptor(context, update))
            assertTrue(AppUpdater.trackPendingDownloadToken(context, recoveryToken))

            val remaining = AppUpdater.cancelPending(
                context = context,
                cancelDownload = { false },
                findPendingDownloads = { tokens ->
                    assertTrue(tokens.contains(recoveryToken))
                    mapOf(recoveryToken to setOf(recoveredId))
                },
                isCompletedDownload = { it == recoveredId }
            )

            assertTrue(remaining.isEmpty())
            assertEquals(setOf(recoveredId), AppUpdater.trackedDownloadIds(context))
            assertTrue(AppUpdater.pendingDownloadTokens(context).isEmpty())
            assertEquals(update, AppUpdater.readPendingUpdateDescriptor(context))
        } finally {
            val editor = preferences.edit()
                .putStringSet("active_download_ids", previousIds)
                .putStringSet("pending_download_tokens", previousTokens)
            if (previousDescriptor == null) editor.remove("pending_update_descriptor")
            else editor.putString("pending_update_descriptor", previousDescriptor)
            editor.commit()
            val modeEditor = modePreferences.edit()
            if (previousMode == null) modeEditor.remove(JarvisAiModePreferences.MODE_KEY)
            else modeEditor.putString(JarvisAiModePreferences.MODE_KEY, previousMode)
            modeEditor.commit()
        }
    }

    private fun assertOfflineBlocked(operation: suspend () -> Any?) = runBlocking {
        val error = runCatching { operation() }.exceptionOrNull()
        assertTrue(
            "Expected an Offline-only policy exception before any network access, got $error",
            error is IllegalStateException && error.message.orEmpty().contains("Offline-only")
        )
    }
}
