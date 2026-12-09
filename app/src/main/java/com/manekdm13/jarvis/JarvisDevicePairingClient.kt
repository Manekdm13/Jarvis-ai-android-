package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.math.BigInteger
import java.net.HttpURLConnection
import java.net.URL
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.SecureRandom
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.util.Locale

/**
 * Device-scoped Android signing identity. The private key never leaves Android Keystore;
 * only its public P-256 coordinates are registered with the already-enrolled Termux device.
 */
internal class JarvisDevicePairingClient(context: Context) {
    private val app = context.applicationContext
    private val preferences = app.getSharedPreferences(PREFERENCES, Context.MODE_PRIVATE)

    fun pair(baseUrl: String, deviceId: String, pairingCode: String): String {
        require(deviceId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) { "Invalid Termux device ID." }
        require(pairingCode.length in 40..100) { "Pairing code is malformed." }
        val keyPair = getOrCreateKeyPair(deviceId)
        val publicKey = keyPair.public as ECPublicKey
        val jwk = JSONObject()
            .put("kty", "EC")
            .put("crv", "P-256")
            .put("x", base64Url(unsigned32(publicKey.w.affineX)))
            .put("y", base64Url(unsigned32(publicKey.w.affineY)))
        val body = JSONObject()
            .put("device_id", deviceId)
            .put("pairing_code", pairingCode)
            .put("public_key", jwk)
        val response = post(baseUrl, "/v1/device/pairing/complete", body)
        check(response.optBoolean("paired")) { response.optString("error", "Pairing was not confirmed.") }
        check(preferences.edit().putString(KEY_DEVICE_ID, deviceId).commit()) {
            "Could not save the paired device ID."
        }
        return "Android is securely paired with Termux device $deviceId."
    }

    /** Dispatch only the persisted, explicitly approved mission payload supplied by the caller. */
    fun dispatch(baseUrl: String, payload: JSONObject): String {
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("No Termux device is paired. Generate a pairing code from Termux first.")
        val dispatchId = payload.optJSONObject("mission")?.optString("id").orEmpty()
        require(dispatchId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}"))) {
            "Approved mission must contain a stable dispatch ID."
        }
        // Persist the exact approved payload before network I/O. A retry can use
        // the same dispatch ID and payload; the Worker maps it to one durable task.
        val stableTaskId = "dispatch-" + sha256Hex("$deviceId:$dispatchId").take(40)
        check(preferences.edit()
            .putString("dispatch_payload_$dispatchId", payload.toString())
            .putString("dispatch_task_$dispatchId", stableTaskId)
            .putString("dispatch_state_$dispatchId", "dispatching")
            .commit()) { "Could not persist the approved dispatch before sending it." }
        val keyPair = getOrCreateKeyPair(deviceId)
        val timestamp = System.currentTimeMillis()
        val nonceBytes = ByteArray(24).also(SecureRandom()::nextBytes)
        val nonce = base64Url(nonceBytes)
        val signedObject = JSONObject()
            .put("device_id", deviceId)
            .put("action", "self_improvement_workspace")
            .put("dispatch_id", dispatchId)
            .put("payload", payload)
        val canonical = "$timestamp.$nonce.${signedObject}"
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(keyPair.private)
        signer.update(canonical.toByteArray(Charsets.UTF_8))
        val signature = base64Url(signer.sign())
        val envelope = JSONObject()
            .put("device_id", deviceId)
            .put("action", "self_improvement_workspace")
            .put("dispatch_id", dispatchId)
            .put("payload", payload)
            .put("timestamp", timestamp)
            .put("nonce", nonce)
            .put("signature", signature)
        val response = post(baseUrl, "/v1/device/tasks/signed", envelope)
        check(response.optString("status") == "queued") {
            response.optString("error", "Worker did not queue the approved mission.")
        }
        val taskId = response.optString("task_id")
        check(taskId == stableTaskId) { "Worker returned a task ID that does not match the persisted dispatch." }
        check(preferences.edit()
            .putString("dispatch_state_$dispatchId", "queued")
            .commit()) { "Task was queued but its recovery state could not be saved." }
        return "Self-improvement mission queued securely. Task ID: $taskId. Dispatch ID: $dispatchId."
    }

    /** Cancel a queued or running Termux task using only the paired Keystore signing identity. */
    fun cancelTask(baseUrl: String, taskId: String): JSONObject {
        require(taskId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,79}"))) { "Invalid task ID." }
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("No Termux device is paired.")
        val timestamp = System.currentTimeMillis()
        val nonce = base64Url(ByteArray(24).also(SecureRandom()::nextBytes))
        val canonical = "$timestamp.$nonce." + JSONObject()
            .put("device_id", deviceId)
            .put("task_id", taskId)
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(getOrCreateKeyPair(deviceId).private)
        signer.update(canonical.toByteArray(Charsets.UTF_8))
        val envelope = JSONObject()
            .put("device_id", deviceId)
            .put("task_id", taskId)
            .put("timestamp", timestamp)
            .put("nonce", nonce)
            .put("signature", base64Url(signer.sign()))
        return post(baseUrl, "/v1/device/tasks/cancel/signed", envelope)
    }

    /** Cancel the newest non-terminal self-improvement dispatch using the Android Keystore identity. */
    fun cancelLatestPendingDispatch(baseUrl: String): JSONObject {
        val pending = preferences.all.entries
            .filter { it.key.startsWith("dispatch_task_") }
            .mapNotNull { entry ->
                val dispatchId = entry.key.removePrefix("dispatch_task_")
                val taskId = entry.value as? String ?: return@mapNotNull null
                val state = preferences.getString("dispatch_state_$dispatchId", "").orEmpty()
                if (state in setOf("completed", "failed", "cancelled")) return@mapNotNull null
                val payload = runCatching {
                    JSONObject(preferences.getString("dispatch_payload_$dispatchId", "{}").orEmpty())
                }.getOrDefault(JSONObject())
                val createdAt = payload.optJSONObject("mission")?.optLong("created_at_ms", 0L) ?: 0L
                Triple(dispatchId, taskId, createdAt)
            }
            .maxByOrNull { it.third }
            ?: throw IllegalStateException("There is no pending self-improvement mission to cancel.")
        val response = cancelTask(baseUrl, pending.second)
        if (response.optString("status") == "cancelled") {
            markDispatchTerminal(pending.first, "cancelled")
        }
        return response.put("dispatch_id", pending.first)
    }

    /** Read durable queue state using the paired Android signing key, never a Termux token. */
    fun taskStatus(baseUrl: String, taskId: String): JSONObject {
        require(taskId.isNotBlank() && taskId.length <= 80) { "Invalid task ID." }
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("No Termux device is paired.")
        val keyPair = getOrCreateKeyPair(deviceId)
        val timestamp = System.currentTimeMillis()
        val nonce = base64Url(ByteArray(24).also(SecureRandom()::nextBytes))
        val canonical = "$timestamp.$nonce." + JSONObject()
            .put("device_id", deviceId)
            .put("task_id", taskId)
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(keyPair.private)
        signer.update(canonical.toByteArray(Charsets.UTF_8))
        val signature = base64Url(signer.sign())
        val query = "device_id=${java.net.URLEncoder.encode(deviceId, "UTF-8")}" +
            "&task_id=${java.net.URLEncoder.encode(taskId, "UTF-8")}" +
            "&timestamp=$timestamp&nonce=$nonce&signature=${java.net.URLEncoder.encode(signature, "UTF-8")}"
        val base = baseUrl.trim().trimEnd('/')
        require(base.startsWith("https://")) { "JARVIS task status requires an HTTPS gateway URL." }
        val connection = (URL("$base/v1/device/tasks/status?$query").openConnection() as HttpURLConnection).apply {
            requestMethod = "GET"
            connectTimeout = 15_000
            readTimeout = 20_000
            setRequestProperty("Accept", "application/json")
        }
        try {
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val result = runCatching { JSONObject(text) }.getOrElse {
                throw IllegalStateException("Task status returned HTTP $status without valid JSON.")
            }
            if (status !in 200..299) {
                throw IllegalStateException(result.optString("error").ifBlank { "Task status returned HTTP $status." })
            }
            val task = result.optJSONObject("task")
            val state = task?.optString("status").orEmpty()
            if (state.isNotBlank()) {
                preferences.edit().putString("task_state_$taskId", state).commit()
            }
            return result
        } finally {
            connection.disconnect()
        }
    }

    /** Reconcile every non-terminal durable dispatch after app restart or foreground resume. */
    fun reconcilePendingDispatches(baseUrl: String): List<JSONObject> {
        val pending = preferences.all.entries
            .filter { it.key.startsWith("dispatch_task_") }
            .mapNotNull { entry ->
                val dispatchId = entry.key.removePrefix("dispatch_task_")
                val taskId = entry.value as? String ?: return@mapNotNull null
                val state = preferences.getString("dispatch_state_$dispatchId", "").orEmpty()
                if (state in setOf("completed", "failed", "cancelled")) null
                else Triple(dispatchId, taskId, state)
            }
        return pending.mapNotNull { (dispatchId, taskId, _) ->
            runCatching {
                val response = taskStatus(baseUrl, taskId)
                val task = response.optJSONObject("task") ?: return@runCatching null
                val state = task.optString("status")
                // Defer terminal persistence until MainActivity durably stores the chat event.
                val payload = runCatching {
                    JSONObject(preferences.getString("dispatch_payload_$dispatchId", "{}").orEmpty())
                }.getOrDefault(JSONObject())
                JSONObject()
                    .put("dispatch_id", dispatchId)
                    .put("task_id", taskId)
                    .put("status", state)
                    .put("title", payload.optJSONObject("mission")?.optString("goal").orEmpty().ifBlank { "JARVIS self-improvement" })
                    .put("task", task)
                    .put("events", response.optJSONArray("events") ?: JSONArray())
            }.getOrNull()
        }
    }

    /** Mark terminal only after the matching conversation event is durably persisted. */
    fun markDispatchTerminal(dispatchId: String, status: String) {
        require(dispatchId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")))
        require(status in setOf("completed", "failed", "cancelled"))
        check(preferences.edit().putString("dispatch_state_$dispatchId", status).commit()) {
            "Could not persist terminal dispatch state."
        }
    }

    private fun getOrCreateKeyPair(deviceId: String): java.security.KeyPair {
        val alias = aliasFor(deviceId)
        val store = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = store.getCertificate(alias)
        if (existing != null) {
            val privateKey = store.getKey(alias, null) as java.security.PrivateKey
            return java.security.KeyPair(existing.publicKey, privateKey)
        }
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE)
        generator.initialize(
            KeyGenParameterSpec.Builder(
                alias,
                KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
            )
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(false)
                .build()
        )
        return generator.generateKeyPair()
    }

    private fun post(baseUrl: String, path: String, body: JSONObject): JSONObject {
        val base = baseUrl.trim().trimEnd('/')
        require(base.startsWith("https://")) { "JARVIS pairing requires an HTTPS gateway URL." }
        val connection = (URL(base + path).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15_000
            readTimeout = 20_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
        }
        try {
            connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = stream?.bufferedReader()?.use { it.readText() }.orEmpty()
            val result = runCatching { JSONObject(text) }.getOrElse {
                throw IllegalStateException("Pairing gateway returned HTTP $status without valid JSON.")
            }
            if (status !in 200..299) {
                throw IllegalStateException(result.optString("error").ifBlank { "Pairing gateway returned HTTP $status." })
            }
            return result
        } finally {
            connection.disconnect()
        }
    }

    private fun sha256Hex(value: String): String =
        java.security.MessageDigest.getInstance("SHA-256")
            .digest(value.toByteArray(Charsets.UTF_8))
            .joinToString("") { "%02x".format(Locale.ROOT, it) }

    private fun aliasFor(deviceId: String): String {
        val digest = java.security.MessageDigest.getInstance("SHA-256")
            .digest(deviceId.toByteArray(Charsets.UTF_8))
        return "jarvis_dispatch_" + digest.take(10).joinToString("") { "%02x".format(Locale.ROOT, it) }
    }

    private fun unsigned32(value: BigInteger): ByteArray {
        val raw = value.toByteArray()
        val trimmed = if (raw.size > 32 && raw[0] == 0.toByte()) raw.copyOfRange(1, raw.size) else raw
        require(trimmed.size <= 32) { "Invalid P-256 public key coordinate." }
        return ByteArray(32 - trimmed.size) + trimmed
    }

    private fun base64Url(value: ByteArray): String =
        Base64.encodeToString(value, Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)

    private companion object {
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val PREFERENCES = "jarvis_device_pairing"
        const val KEY_DEVICE_ID = "paired_termux_device_id"
    }
}
