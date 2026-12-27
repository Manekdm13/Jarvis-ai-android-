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
    private val preferences = JarvisEncryptedPreferences(app, PREFERENCES, STORAGE_KEY_ALIAS)

    /** Establish the socket under the mode gate; response reads stay outside the lock. */
    private fun connectAdmittedNetworkRequest(operation: String, connection: HttpURLConnection) {
        JarvisAiModePreferences.connectAdmittedNetworkRequest(app, operation, connection)
    }

    private fun requireAdmittedNetworkRequest(operation: String, connection: HttpURLConnection) {
        JarvisAiModePreferences.requireNetworkRequestAdmitted(app, operation, connection)
    }

    fun pair(baseUrl: String, deviceId: String, pairingCode: String): String {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Termux device pairing")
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
        check(preferences.putStrings(mapOf(KEY_DEVICE_ID to deviceId))) {
            "Could not save the paired device ID securely."
        }
        return "Android is securely paired with Termux device $deviceId."
    }

    /** Pair a separate dedicated-host identity without replacing legacy Termux pairing. */
    fun pairDedicatedHost(baseUrl: String, hostId: String, pairingCode: String): String {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Dedicated-host pairing")
        require(hostId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) { "Invalid dedicated host ID." }
        require(hostId != preferences.getString(KEY_DEVICE_ID, null)) {
            "Dedicated host must use a different device identity from the paired Termux agent."
        }
        require(pairingCode.length in 40..100) { "Host pairing code is malformed." }
        val keyPair = getOrCreateKeyPair(hostId)
        val publicKey = keyPair.public as ECPublicKey
        val jwk = JSONObject().put("kty", "EC").put("crv", "P-256")
            .put("x", base64Url(unsigned32(publicKey.w.affineX)))
            .put("y", base64Url(unsigned32(publicKey.w.affineY)))
        val response = post(baseUrl, "/v1/device/pairing/complete", JSONObject()
            .put("device_id", hostId).put("pairing_code", pairingCode).put("public_key", jwk))
        check(response.optBoolean("paired")) { response.optString("error", "Host pairing was not confirmed.") }
        check(preferences.putStrings(mapOf(KEY_HOST_DEVICE_ID to hostId))) { "Could not save the dedicated host identity securely." }
        return "Android signing identity paired with dedicated host $hostId. This does not qualify or enable the host."
    }

    /**
     * Queue an approved waiting mission only after the authenticated Worker
     * readiness gate confirms the configured, enrolled, paired and recently
     * healthy dedicated host. The root-owned host service still verifies its
     * signed host qualification and exact owner approval for this attempt.
     */
    fun dispatchDedicatedHost(baseUrl: String, missionId: String, payload: JSONObject,
        missionStore: JarvisSelfImprovementMissionStore, nowMillis: Long = System.currentTimeMillis()): String {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Dedicated-host mission dispatch")
        val hostId = preferences.getString(KEY_HOST_DEVICE_ID, null)
            ?: throw IllegalStateException("No dedicated host is paired.")
        val mission = missionStore.findApprovedWaitingForDedicatedHostMissions(nowMillis)
            .firstOrNull { it.id == missionId }
            ?: throw IllegalStateException("Mission is not persisted, owner-approved, unexpired, and waiting for the dedicated-host gate.")
        check(missionStore.loadError == null) {
            missionStore.loadError ?: "The encrypted mission ledger is unavailable."
        }
        val readiness = dedicatedHostReadiness(baseUrl)
        val host = readiness.optJSONObject("host")
        check(readiness.optBoolean("ok", false) &&
            host != null &&
            host.optBoolean("dispatchEligible", false) &&
            host.optString("deviceId") == hostId) {
            readiness.optString("reason").ifBlank {
                "The paired dedicated host is not eligible for dispatch."
            }
        }
        val envelope = payload.optJSONObject("mission") ?: throw IllegalArgumentException("A signed mission envelope is required.")
        require(envelope.optString("id") == mission.id && envelope.opt("approved_by_user") == true) {
            "Host payload does not match the persisted approved mission."
        }
        validateDedicatedHostApproval(envelope, payload, mission.id, mission.allowedPaths, nowMillis)
        require(payload.optString("base_revision").matches(Regex("[0-9a-f]{40}"))) {
            "Host dispatch requires an immutable full source revision."
        }
        val attemptId = envelope.getJSONObject("execution_approval").getString("attempt_id")
        val dispatchId = JarvisDedicatedHostDispatchIdentity.dispatchId(hostId, missionId, attemptId)
        val stableTaskId = JarvisDedicatedHostDispatchIdentity.taskId(hostId, dispatchId)
        check(preferences.putStrings(mapOf("host_dispatch_payload_$dispatchId" to payload.toString(),
            "host_dispatch_task_$dispatchId" to stableTaskId, "host_dispatch_state_$dispatchId" to "dispatching"))) {
            "Could not persist the approved host dispatch before network I/O."
        }
        val keyPair = getOrCreateKeyPair(hostId)
        val timestamp = System.currentTimeMillis()
        val nonce = base64Url(ByteArray(24).also(SecureRandom()::nextBytes))
        val signedObject = JSONObject().put("device_id", hostId).put("action", "firecracker_execution")
            .put("dispatch_id", dispatchId).put("payload", payload)
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(keyPair.private)
        signer.update("$timestamp.$nonce.$signedObject".toByteArray(Charsets.UTF_8))
        val response = post(baseUrl, "/v1/device/tasks/signed", JSONObject()
            .put("device_id", hostId).put("action", "firecracker_execution").put("dispatch_id", dispatchId)
            .put("payload", payload).put("timestamp", timestamp).put("nonce", nonce)
            .put("signature", base64Url(signer.sign())))
        check(response.optString("status") == "queued" && response.optString("task_id") == stableTaskId) {
            response.optString("error", "Worker did not confirm the stable dedicated-host task.")
        }
        check(preferences.putStrings(mapOf("host_dispatch_state_$dispatchId" to "queued"))) {
            "Host task was queued but its recovery state could not be persisted."
        }
        return "Firecracker dispatch envelope queued for paired host $hostId. The dedicated host must still verify the owner signature and execution evidence; nothing has executed yet."
    }

    /** Signs one exact gateway HTTP request using the Android Keystore key registered during pairing. */
    fun signGatewayRequest(method: String, pathAndQuery: String, body: String): Map<String, String> {
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("Pair this Android installation with an enrolled Termux device before using the online gateway.")
        require(pathAndQuery.startsWith("/") && !pathAndQuery.startsWith("//")) { "Invalid gateway request path." }
        val timestamp = System.currentTimeMillis().toString()
        val nonce = base64Url(ByteArray(24).also(SecureRandom()::nextBytes))
        val canonical = listOf(timestamp, nonce, method.uppercase(Locale.ROOT), pathAndQuery, sha256Hex(body)).joinToString(".")
        val signer = Signature.getInstance("SHA256withECDSA")
        signer.initSign(getOrCreateKeyPair(deviceId).private)
        signer.update(canonical.toByteArray(Charsets.UTF_8))
        return mapOf("X-Jarvis-Device-Id" to deviceId, "X-Jarvis-Timestamp" to timestamp, "X-Jarvis-Nonce" to nonce, "X-Jarvis-Signature" to base64Url(signer.sign()))
    }
    /**
     * Read the server-side dedicated-host readiness gate using this Android
     * installation's paired-device P-256 key. The response is informational;
     * the host service still verifies its own signed qualification and each
     * exact owner approval before running any guest.
     */
    fun dedicatedHostReadiness(baseUrl: String): JSONObject {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Dedicated-host readiness")
        val path = "/v1/missions/host/status"
        val body = JSONObject()
        val base = baseUrl.trim().trimEnd('/')
        require(base.startsWith("https://")) { "Dedicated-host readiness requires an HTTPS gateway URL." }
        val signedHeaders = signGatewayRequest("POST", path, body.toString())
        val connection = (URL(base + path).openConnection() as HttpURLConnection).apply {
            requestMethod = "POST"
            connectTimeout = 15_000
            readTimeout = 20_000
            doOutput = true
            setRequestProperty("Content-Type", "application/json; charset=utf-8")
            setRequestProperty("Accept", "application/json")
            signedHeaders.forEach { (name, value) -> setRequestProperty(name, value) }
        }
        try {
            connectAdmittedNetworkRequest("Paired-device request", connection)
            requireAdmittedNetworkRequest("Paired-device request", connection)
            connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Paired-device request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = readBoundedGatewayResponse(stream, MAX_TASK_STATUS_RESPONSE_BYTES)
            val result = runCatching { JSONObject(text) }.getOrElse {
                throw IllegalStateException("Dedicated-host readiness returned HTTP $status without valid JSON.")
            }
            if (status !in 200..299) {
                throw IllegalStateException(
                    result.optString("error").ifBlank { "Dedicated-host readiness returned HTTP $status." }
                )
            }
            return result
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Dispatch only the persisted, explicitly approved mission payload supplied by the caller. */
    fun dispatch(baseUrl: String, payload: JSONObject): String {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Termux mission dispatch")
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("No Termux device is paired. Generate a pairing code from Termux first.")
        val dispatchId = payload.optJSONObject("mission")?.optString("id").orEmpty()
        require(dispatchId.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}"))) {
            "Approved mission must contain a stable dispatch ID."
        }
        // Persist the exact approved payload before network I/O. A retry can use
        // the same dispatch ID and payload; the Worker maps it to one durable task.
        val stableTaskId = "dispatch-" + sha256Hex("$deviceId:$dispatchId").take(40)
        check(preferences.putStrings(mapOf(
            "dispatch_payload_$dispatchId" to payload.toString(),
            "dispatch_task_$dispatchId" to stableTaskId,
            "dispatch_state_$dispatchId" to "dispatching",
        ))) { "Could not persist the approved dispatch securely before sending it." }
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
        check(preferences.putStrings(mapOf("dispatch_state_$dispatchId" to "queued"))) {
            "Task was queued but its recovery state could not be saved securely."
        }
        return "Self-improvement mission queued securely. Task ID: $taskId. Dispatch ID: $dispatchId."
    }

    /** Read durable queue state using the paired Android signing key, never a Termux token. */
    fun taskStatus(baseUrl: String, taskId: String): JSONObject {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Remote task status")
        val deviceId = preferences.getString(KEY_DEVICE_ID, null)
            ?: throw IllegalStateException("No Termux device is paired.")
        return taskStatusForDevice(baseUrl, taskId, deviceId)
    }

    /** Read queue state for either the paired Termux identity or the separate host identity. */
    private fun taskStatusForDevice(baseUrl: String, taskId: String, deviceId: String): JSONObject {
        require(taskId.isNotBlank() && taskId.length <= 80) { "Invalid task ID." }
        require(deviceId.matches(Regex("[A-Za-z0-9._-]{1,64}"))) { "Invalid device ID." }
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
            connectAdmittedNetworkRequest("Paired-device request", connection)
            requireAdmittedNetworkRequest("Paired-device request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = readBoundedGatewayResponse(stream, MAX_TASK_STATUS_RESPONSE_BYTES)
            val result = runCatching { JSONObject(text) }.getOrElse {
                throw IllegalStateException("Task status returned HTTP $status without valid JSON.")
            }
            if (status !in 200..299) {
                throw IllegalStateException(result.optString("error").ifBlank { "Task status returned HTTP $status." })
            }
            val task = result.optJSONObject("task")
            val state = task?.optString("status").orEmpty()
            if (state.isNotBlank()) {
                check(preferences.putStrings(mapOf("task_state_$taskId" to state))) {
                    "Could not persist the recovered task state securely."
                }
            }
            return result
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
        }
    }

    /** Reconcile every non-terminal durable dispatch after app restart or foreground resume. */
    fun reconcilePendingDispatches(baseUrl: String): List<JSONObject> {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Remote dispatch reconciliation")
        val pending = preferences.allStringEntries().entries
            .filter { it.key.startsWith("dispatch_task_") }
            .mapNotNull { entry ->
                val dispatchId = entry.key.removePrefix("dispatch_task_")
                val taskId = entry.value
                val state = preferences.getString("dispatch_state_$dispatchId", "").orEmpty()
                if (state in setOf("completed", "failed", "cancelled")) null
                else Triple(dispatchId, taskId, state)
            }
        return pending.mapNotNull { (dispatchId, taskId, _) ->
            runCatching {
                val response = taskStatus(baseUrl, taskId)
                val task = response.optJSONObject("task") ?: return@runCatching null
                val state = task.optString("status")
                if (state.isNotBlank()) {
                    check(preferences.putStrings(mapOf("dispatch_state_$dispatchId" to state))) {
                        "Could not persist reconciled dispatch state securely."
                    }
                }
                val payload = JSONObject(preferences.getString("dispatch_payload_$dispatchId", "{}").orEmpty())
                JSONObject()
                    .put("dispatch_id", dispatchId)
                    .put("task_id", taskId)
                    .put("title", payload.optJSONObject("mission")?.optString("goal").orEmpty().ifBlank { "JARVIS self-improvement" })
                    .put("task", task)
                    .put("events", response.optJSONArray("events") ?: JSONArray())
            }.getOrNull()
        }
    }

    /** Reconcile queued dedicated-host attempts independently of the legacy Termux device. */
    fun reconcilePendingDedicatedHostDispatches(baseUrl: String): List<JSONObject> {
        JarvisAiModePreferences.requireNetworkAllowed(app, "Dedicated-host dispatch reconciliation")
        val hostId = preferences.getString(KEY_HOST_DEVICE_ID, null) ?: return emptyList()
        val pending = preferences.allStringEntries().entries
            .filter { it.key.startsWith("host_dispatch_task_") }
            .mapNotNull { entry ->
                val dispatchId = entry.key.removePrefix("host_dispatch_task_")
                val taskId = entry.value
                val state = preferences.getString("host_dispatch_state_$dispatchId", "").orEmpty()
                if (state in setOf("completed", "failed", "cancelled")) null
                else Triple(dispatchId, taskId, state)
            }
        return pending.mapNotNull { (dispatchId, taskId, _) ->
            runCatching {
                val response = taskStatusForDevice(baseUrl, taskId, hostId)
                val task = response.optJSONObject("task") ?: return@runCatching null
                val state = task.optString("status")
                if (state.isNotBlank()) {
                    check(preferences.putStrings(mapOf("host_dispatch_state_$dispatchId" to state))) {
                        "Could not persist reconciled dedicated-host dispatch state securely."
                    }
                }
                val payload = JSONObject(
                    preferences.getString("host_dispatch_payload_$dispatchId", "{}").orEmpty()
                )
                JSONObject()
                    .put("execution_target", "dedicated_host")
                    .put("dispatch_id", dispatchId)
                    .put("task_id", taskId)
                    .put("title", payload.optJSONObject("mission")?.optString("goal").orEmpty()
                        .ifBlank { "JARVIS dedicated-host execution" })
                    .put("task", task)
                    .put("events", response.optJSONArray("events") ?: JSONArray())
            }.getOrNull()
        }
    }

    /**
     * Validate the exact host approval envelope locally against this install's
     * pinned Android owner-key identity. The detached ECDSA signature itself
     * is still verified by the root-owned host before it reads workspace bytes.
     */
    private fun validateDedicatedHostApproval(
        envelope: JSONObject,
        payload: JSONObject,
        missionId: String,
        missionAllowedPaths: Set<String>,
        nowMillis: Long
    ) {
        val approval = envelope.optJSONObject("execution_approval")
            ?: throw IllegalArgumentException("A cryptographic owner execution approval is required.")
        require(approval.optString("mission_id") == missionId) {
            "Owner approval is bound to a different mission."
        }

        val ownerRegistration = JarvisOwnerApprovalSigner().registration(app)
        require(ownerRegistration.hardwareBacked) {
            "Dedicated-host execution requires a hardware-backed Android owner signing key."
        }
        require(JarvisOwnerApprovalSignatureEncoding.isCanonicalBase64UrlDerEcdsa(
            approval.optString("signature")
        )) {
            "Owner approval detached signature is not canonical P-256 DER."
        }

        val plainApproval = JarvisOwnerApprovalCanonicalizer.toPlainObject(approval).toMutableMap()
        plainApproval.remove("signature")
        JarvisOwnerApprovalEnvelopeValidator.validate(
            plainApproval,
            expectedOwnerId = ownerRegistration.ownerId,
            expectedSigningKeyId = ownerRegistration.signingKeyId,
            nowMillis = nowMillis
        )

        val tasks = envelope.optJSONArray("tasks")
            ?: throw IllegalArgumentException("Mission task list is required.")
        require(tasks.length() in 1..32)
        val taskIds = (0 until tasks.length()).map { index ->
            tasks.optJSONObject(index)?.optString("id").orEmpty()
        }
        val approvedTaskId = plainApproval["task_id"] as? String
        require(taskIds.all { it.matches(Regex("[A-Za-z0-9][A-Za-z0-9._-]{0,63}")) } &&
            taskIds.distinct().size == taskIds.size &&
            approvedTaskId != null && approvedTaskId in taskIds) {
            "Owner approval must bind one unique task in this mission."
        }

        val profiles = payload.optJSONArray("profiles")
            ?: throw IllegalArgumentException("A fixed host profile is required.")
        val checks = payload.optJSONArray("checks")
            ?: throw IllegalArgumentException("A fixed host check is required.")
        val profileToCheck = mapOf(
            "python-tests" to "python_tests",
            "python-compile" to "python_compile",
            "worker-specialists" to "worker_specialist_tests"
        )
        require(profiles.length() == 1 && checks.length() == 1) {
            "Exactly one fixed host profile and check are required."
        }
        val profile = profiles.opt(0) as? String
            ?: throw IllegalArgumentException("Host profile must be a string.")
        val check = checks.opt(0) as? String
            ?: throw IllegalArgumentException("Host check must be a string.")
        require(plainApproval["command_profile"] == profile &&
            profileToCheck[profile] == check) {
            "Owner approval must bind one supported fixed profile and check."
        }

        val approvedPaths = plainApproval["allowed_paths"] as? List<*>
            ?: throw IllegalArgumentException("Owner-approved paths are required.")
        require(missionAllowedPaths.isNotEmpty() &&
            approvedPaths.all { item ->
                val approvedPath = item as? String ?: return@all false
                missionAllowedPaths.any { missionPath ->
                    approvedPath == missionPath || approvedPath.startsWith("$missionPath/")
                }
            }) {
            "Owner approval attempts to widen the persisted mission's repository path scope."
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
            connectAdmittedNetworkRequest("Paired-device request", connection)
            requireAdmittedNetworkRequest("Paired-device request", connection)
            connection.outputStream.use { it.write(body.toString().toByteArray(Charsets.UTF_8)) }
            requireAdmittedNetworkRequest("Paired-device request", connection)
            val status = connection.responseCode
            val stream = if (status in 200..299) connection.inputStream else connection.errorStream
            val text = readBoundedGatewayResponse(stream, MAX_PAIRING_RESPONSE_BYTES)
            val result = runCatching { JSONObject(text) }.getOrElse {
                throw IllegalStateException("Pairing gateway returned HTTP $status without valid JSON.")
            }
            if (status !in 200..299) {
                throw IllegalStateException(result.optString("error").ifBlank { "Pairing gateway returned HTTP $status." })
            }
            return result
        } finally {
            JarvisAiModePreferences.disconnectAdmittedNetworkRequest(connection)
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
        const val STORAGE_KEY_ALIAS = "jarvis_device_pairing_storage_v1"
        const val KEY_DEVICE_ID = "paired_termux_device_id"
        const val KEY_HOST_DEVICE_ID = "paired_dedicated_host_device_id"
        const val MAX_PAIRING_RESPONSE_BYTES = 64 * 1024
        const val MAX_TASK_STATUS_RESPONSE_BYTES = 1024 * 1024
    }
}
