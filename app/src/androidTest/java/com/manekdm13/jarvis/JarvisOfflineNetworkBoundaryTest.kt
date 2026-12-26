package com.manekdm13.jarvis

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import kotlinx.coroutines.runBlocking
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import org.json.JSONObject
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
    fun onlyTheOwnerStartedModelDownloadIsAllowedInOfflineOnlyMode() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        var connected = false
        val connection = object : HttpURLConnection(URL("https://example.com/model")) {
            override fun connect() { connected = true }
            override fun disconnect() = Unit
            override fun usingProxy(): Boolean = false
        }
        try {
            JarvisAiModePreferences.save(context, AiMode.OFFLINE_ONLY)

            // The ordinary network policy remains closed.
            val ordinaryNetworkError = runCatching {
                JarvisAiModePreferences.requireNetworkAllowed(context, "Unapproved network request")
            }.exceptionOrNull()
            assertTrue(
                "An ordinary JARVIS network request escaped Offline-only mode.",
                ordinaryNetworkError is IllegalStateException &&
                    ordinaryNetworkError.message.orEmpty().contains("Offline-only")
            )
            assertFalse("Ordinary network policy unexpectedly allowed access.", JarvisAiModePreferences.allowsNetwork(context))

            // The dedicated model-download entry point is the sole documented setup exception.
            JarvisLocalModelManager.connectForDownload(context, connection)
            assertTrue("Owner-requested model download did not reach the connection.", connected)
        } finally {
            val editor = preferences.edit()
            if (previous == null) editor.remove(JarvisAiModePreferences.MODE_KEY)
            else editor.putString(JarvisAiModePreferences.MODE_KEY, previous)
            editor.commit()
            connection.disconnect()
        }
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

    private fun assertOfflineBlocked(operation: suspend () -> Any?) = runBlocking {
        val error = runCatching { operation() }.exceptionOrNull()
        assertTrue(
            "Expected an Offline-only policy exception before any network access, got $error",
            error is IllegalStateException && error.message.orEmpty().contains("Offline-only")
        )
    }
}
