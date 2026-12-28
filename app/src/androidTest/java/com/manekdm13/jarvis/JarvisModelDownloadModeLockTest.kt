package com.manekdm13.jarvis

import android.content.Context
import androidx.test.ext.junit.runners.AndroidJUnit4
import androidx.test.platform.app.InstrumentationRegistry
import java.net.HttpURLConnection
import java.net.URL
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import org.junit.runner.RunWith

@RunWith(AndroidJUnit4::class)
class JarvisModelDownloadModeLockTest {
    private val context: Context
        get() = InstrumentationRegistry.getInstrumentation().targetContext.applicationContext

    @Test
    fun offlineModeChangeDoesNotWaitForOwnerInitiatedModelSocketConnect() {
        val preferences = context.getSharedPreferences(
            JarvisAiModePreferences.PREFERENCES_NAME,
            Context.MODE_PRIVATE
        )
        val previous = preferences.getString(JarvisAiModePreferences.MODE_KEY, null)
        val connectEntered = CountDownLatch(1)
        val releaseConnect = CountDownLatch(1)
        val modeSaveFinished = CountDownLatch(1)
        val workerFailure = AtomicReference<Throwable?>(null)
        val modelUrl = URL(
            "https://huggingface.co/litert-community/Qwen3-1.7B/resolve/" +
                "ebb4eef4c07c0ecf019fa3cf7b501771d44ca21f/Qwen3_1.7B.litertlm?download=true"
        )
        val connection = BlockingConnectConnection(modelUrl, connectEntered, releaseConnect)

        try {
            JarvisAiModePreferences.save(context, AiMode.AUTO)
            val downloadThread = Thread {
                try {
                    JarvisLocalModelManager.connectOwnerInitiatedModelDownload(connection)
                } catch (error: Throwable) {
                    workerFailure.compareAndSet(null, error)
                }
            }
            downloadThread.start()
            assertTrue(
                "The model connection did not enter connect().",
                connectEntered.await(5, TimeUnit.SECONDS)
            )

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
                "Offline-only mode change waited for blocking model network I/O.",
                modeSaveFinished.await(1, TimeUnit.SECONDS)
            )
            assertEquals(AiMode.OFFLINE_ONLY, JarvisAiModePreferences.current(context))

            releaseConnect.countDown()
            downloadThread.join(5_000)
            modeSwitchThread.join(5_000)
            assertTrue("The model connect worker did not finish.", !downloadThread.isAlive)
            workerFailure.get()?.let {
                throw AssertionError("A concurrency-test worker failed.", it)
            }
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
        private val releaseConnect: CountDownLatch
    ) : HttpURLConnection(url) {
        override fun connect() {
            connectEntered.countDown()
            check(releaseConnect.await(5, TimeUnit.SECONDS)) {
                "Test did not release the simulated model socket connection."
            }
            connected = true
        }

        override fun disconnect() {
            connected = false
        }

        override fun usingProxy(): Boolean = false
    }
}
