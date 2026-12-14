package com.manekdm13.jarvis

import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.os.Message
import android.os.Messenger
import android.os.ParcelFileDescriptor
import android.os.Process
import android.util.Log
import java.io.File
import java.net.InetSocketAddress
import java.net.Socket
import java.util.concurrent.TimeUnit

/**
 * Non-production capability probe for Android's OS-managed isolated-process boundary.
 *
 * This service intentionally accepts only a fixed diagnostic request. It does not execute
 * model-generated commands or project code. The probe measures UID/permission separation,
 * direct-path isolation, descriptor handoff, loopback networking, and fixed binary launch.
 */
class JarvisIsolatedSandboxProbeService : Service() {
    companion object {
        const val ACTION_PROBE = "com.manekdm13.jarvis.action.ISOLATED_SANDBOX_PROBE"
        const val MSG_PROBE = 1
        const val MSG_RESULT = 2
        private const val TAG = "JarvisSandboxProbe"
    }

    private lateinit var messenger: Messenger
    private lateinit var worker: HandlerThread

    override fun onCreate() {
        super.onCreate()
        worker = HandlerThread("jarvis-isolated-sandbox-probe").also { it.start() }
        messenger = Messenger(Handler(worker.looper) { message ->
            if (message.what == MSG_PROBE) runProbe(message)
            true
        })
    }

    override fun onBind(intent: Intent?): IBinder = messenger.binder

    override fun onDestroy() {
        worker.quitSafely()
        super.onDestroy()
    }

    private fun runProbe(message: Message) {
        val request = message.data
        val result = Bundle().apply {
            putInt("sandbox_uid", Process.myUid())
            putBoolean("is_isolated", Build.VERSION.SDK_INT >= 28 && Process.isIsolated())
            putBoolean(
                "has_internet_permission",
                checkSelfPermission(android.Manifest.permission.INTERNET) == PackageManager.PERMISSION_GRANTED
            )
            putBoolean("parent_private_path_readable", request.getString("parent_private_path")
                ?.let { File(it).canRead() } ?: false)
        }

        val descriptorContent = try {
            val descriptor = if (Build.VERSION.SDK_INT >= 33) {
                request.getParcelable("transfer_fd", ParcelFileDescriptor::class.java)
            } else {
                @Suppress("DEPRECATION")
                request.getParcelable<ParcelFileDescriptor>("transfer_fd")
            }
            descriptor?.use { ParcelFileDescriptor.AutoCloseInputStream(it).bufferedReader().use { reader -> reader.readText() } }
        } catch (error: Exception) {
            result.putString("descriptor_error", error.javaClass.simpleName)
            null
        }
        result.putString("descriptor_content", descriptorContent)

        val loopbackPort = request.getInt("loopback_port", 0)
        val loopbackAllowed = if (loopbackPort in 1..65535) {
            runCatching {
                Socket().use { socket ->
                    socket.connect(InetSocketAddress("127.0.0.1", loopbackPort), 500)
                    true
                }
            }.getOrDefault(false)
        } else {
            false
        }
        result.putBoolean("loopback_connect_allowed", loopbackAllowed)

        try {
            val child = ProcessBuilder("/system/bin/id").redirectErrorStream(true).start()
            val completed = child.waitFor(2, TimeUnit.SECONDS)
            if (!completed) {
                child.destroyForcibly()
                result.putBoolean("fixed_binary_spawn_supported", false)
                result.putString("fixed_binary_error", "timeout")
            } else {
                val output = child.inputStream.bufferedReader().use { it.readText() }.trim()
                val childUid = Regex("uid=(\\d+)").find(output)?.groupValues?.getOrNull(1)?.toIntOrNull()
                result.putBoolean("fixed_binary_spawn_supported", child.exitValue() == 0)
                result.putString("fixed_binary_output", output.take(300))
                result.putInt("child_uid", childUid ?: -1)
                result.putBoolean("child_uid_matches_sandbox", childUid == Process.myUid())
            }
        } catch (error: Exception) {
            result.putBoolean("fixed_binary_spawn_supported", false)
            result.putString("fixed_binary_error", error.javaClass.simpleName)
        }

        Log.i(TAG, "isolated=${result.getBoolean("is_isolated")} uid=${result.getInt("sandbox_uid")} " +
            "internet=${result.getBoolean("has_internet_permission")} loopback=${result.getBoolean("loopback_connect_allowed")} " +
            "spawn=${result.getBoolean("fixed_binary_spawn_supported")}")

        runCatching {
            message.replyTo?.send(Message.obtain(null, MSG_RESULT).apply { data = result })
        }.onFailure { Log.w(TAG, "Probe result could not be returned", it) }
    }
}
