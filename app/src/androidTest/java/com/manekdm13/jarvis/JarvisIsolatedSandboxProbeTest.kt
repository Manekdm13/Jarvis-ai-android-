package com.manekdm13.jarvis

import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.ServiceConnection
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import android.os.IBinder
import androidx.test.core.app.ApplicationProvider
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.net.InetAddress
import java.net.ServerSocket
import java.net.SocketTimeoutException
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

class JarvisIsolatedSandboxProbeTest {
    private val context: Context = ApplicationProvider.getApplicationContext()

    @Test
    fun isolatedServiceSeparatesUidAndPermissionsWhileAcceptingOnlyGrantedFileDescriptors() {
        val privateMarker = File(context.filesDir, "sandbox-parent-private-marker.txt")
        privateMarker.writeText("parent-only-secret")
        val transferFile = File(context.cacheDir, "sandbox-approved-transfer.txt")
        transferFile.writeText("explicitly-passed-project-input")

        ServerSocket(0, 1, InetAddress.getByName("127.0.0.1")).use { server ->
            server.soTimeout = 1_000
            val resultLatch = CountDownLatch(1)
            var response: Bundle? = null
            var sendFailure: Throwable? = null
            val reply = Messenger(Handler(Looper.getMainLooper()) { message ->
                if (message.what == JarvisIsolatedSandboxProbeService.MSG_RESULT) {
                    response = message.data
                    resultLatch.countDown()
                }
                true
            })
            val connection = object : ServiceConnection {
                override fun onServiceConnected(name: ComponentName, binder: IBinder) {
                    try {
                        val request = Message.obtain(null, JarvisIsolatedSandboxProbeService.MSG_PROBE)
                        request.replyTo = reply
                        request.data = Bundle().apply {
                            putString("parent_private_path", privateMarker.absolutePath)
                            putInt("loopback_port", server.localPort)
                            putParcelable(
                                "transfer_fd",
                                ParcelFileDescriptor.open(transferFile, ParcelFileDescriptor.MODE_READ_ONLY)
                            )
                        }
                        Messenger(binder).send(request)
                    } catch (error: Throwable) {
                        sendFailure = error
                        resultLatch.countDown()
                    }
                }

                override fun onServiceDisconnected(name: ComponentName) = Unit
            }

            val bound = context.bindService(
                Intent(context, JarvisIsolatedSandboxProbeService::class.java),
                connection,
                Context.BIND_AUTO_CREATE
            )
            assertTrue("The isolated probe service must bind.", bound)
            try {
                assertTrue("The isolated service must return its probe evidence.", resultLatch.await(8, TimeUnit.SECONDS))
                assertNull("The isolated service request must be delivered.", sendFailure)
                val evidence = response ?: throw AssertionError("The isolated service returned no evidence.")

                assertNotEquals("The service must run under a distinct UID.", android.os.Process.myUid(), evidence.getInt("sandbox_uid"))
                assertTrue("The service must be OS-isolated.", evidence.getBoolean("is_isolated"))
                assertFalse("The isolated service must not inherit INTERNET permission.", evidence.getBoolean("has_internet_permission"))
                assertFalse("The isolated service must not read the parent's private file by path.", evidence.getBoolean("parent_private_path_readable"))
                assertEquals("Only the explicitly transferred descriptor should expose project input.",
                    "explicitly-passed-project-input", evidence.getString("descriptor_content"))
                assertFalse("The isolated service must not connect to the parent's loopback listener.",
                    evidence.getBoolean("loopback_connect_allowed"))

                if (evidence.getBoolean("fixed_binary_spawn_supported")) {
                    assertTrue("A child process must retain the isolated UID.",
                        evidence.getBoolean("child_uid_matches_sandbox"))
                }
            } finally {
                context.unbindService(connection)
            }

            val accepted = try {
                server.accept().use { true }
            } catch (_: SocketTimeoutException) {
                false
            }
            assertFalse("The isolated process must not establish loopback network connections.", accepted)
        }
    }
}
