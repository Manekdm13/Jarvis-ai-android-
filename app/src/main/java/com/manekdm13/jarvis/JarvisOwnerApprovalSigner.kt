package com.manekdm13.jarvis

import android.app.Activity
import android.content.DialogInterface
import android.hardware.biometrics.BiometricPrompt
import android.os.Build
import android.os.CancellationSignal
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyInfo
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.math.BigInteger
import java.security.KeyFactory
import java.security.KeyPairGenerator
import java.security.KeyStore
import java.security.Signature
import java.security.interfaces.ECPublicKey
import java.security.spec.ECGenParameterSpec
import java.security.MessageDigest
import java.util.Locale
import java.util.concurrent.Executor

internal data class JarvisOwnerKeyRegistration(
    val ownerId: String,
    val signingKeyId: String,
    val publicKeyJwk: JSONObject,
    val fingerprintSha256: String,
    val hardwareBacked: Boolean
)

/**
 * Non-exportable, per-use-authenticated owner signing key.
 *
 * The host must pin the returned public JWK and exact owner/key IDs out of band.
 * This class signs only the canonical approval payload; it does not provision or
 * qualify a host and it never exports the private key.
 */
internal class JarvisOwnerApprovalSigner {
    fun registration(): JarvisOwnerKeyRegistration {
        val keyPair = getOrCreateKeyPair()
        val publicKey = keyPair.public as? ECPublicKey
            ?: error("Owner approval key is not an EC P-256 key.")
        val x = unsigned32(publicKey.w.affineX)
        val y = unsigned32(publicKey.w.affineY)
        val fingerprint = sha256Hex(publicKey.encoded)
        val keyId = "jarvis-owner-p256-" + fingerprint.take(24)
        val jwk = JSONObject()
            .put("kty", "EC")
            .put("crv", "P-256")
            .put("x", base64Url(x))
            .put("y", base64Url(y))
            .put("use", "sig")
            .put("alg", "ES256")
            .put("kid", keyId)
        return JarvisOwnerKeyRegistration(
            ownerId = OWNER_ID,
            signingKeyId = keyId,
            publicKeyJwk = jwk,
            fingerprintSha256 = fingerprint,
            hardwareBacked = isHardwareBacked(keyPair.private)
        )
    }

    /** Signs one exact registered Worker tool and input after a fresh biometric prompt. */
    fun signToolActionWithBiometric(
        activity: Activity,
        toolName: String,
        input: JSONObject,
        onSigned: (JSONObject) -> Unit,
        onError: (String) -> Unit
    ) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            onError("Owner approval signing requires Android 9 or later biometric crypto support.")
            return
        }
        try {
            val registration = registration()
            check(registration.hardwareBacked) {
                "This device did not report hardware-backed owner key storage; signing is disabled."
            }
            val pairedDeviceId = JarvisDevicePairingClient(activity).requirePairedDeviceId()
            val inputValues = JarvisOwnerApprovalCanonicalizer.toPlainObject(input)
            val unsignedValues = JarvisOwnerActionApprovalEnvelope.create(
                ownerId = registration.ownerId,
                signingKeyId = registration.signingKeyId,
                deviceId = pairedDeviceId,
                toolName = toolName,
                input = inputValues
            )
            val unsigned = JSONObject().apply {
                unsignedValues.forEach { (key, value) ->
                    put(key, if (key == "input") input else value)
                }
            }
            val approvalBytes = JarvisOwnerApprovalCanonicalizer.approvalBytes(unsignedValues)
            val signature = Signature.getInstance(SIGNATURE_ALGORITHM)
            signature.initSign(getOrCreateKeyPair().private)

            val executor: Executor = activity.mainExecutor
            val prompt = BiometricPrompt.Builder(activity)
                .setTitle("Approve JARVIS tool action")
                .setSubtitle("Authenticate to approve this exact action: $toolName")
                .setNegativeButton("Cancel", executor) { _: DialogInterface, _: Int ->
                    onError("Owner approval signing was cancelled. No action was sent.")
                }
                .build()
            prompt.authenticate(
                BiometricPrompt.CryptoObject(signature),
                CancellationSignal(),
                executor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        onError("Owner authentication failed: $errString")
                    }

                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        try {
                            val authenticatedSignature = result.cryptoObject?.signature
                                ?: error("Android did not return the authenticated signing operation.")
                            val signedBytes = JarvisOwnerApprovalSignatureOperation.signAfterAuthentication(
                                authenticatedSignature,
                                approvalBytes
                            )
                            onSigned(
                                JSONObject(unsigned.toString())
                                    .put("signature", JarvisOwnerApprovalSignatureEncoding.encodeDerEcdsa(signedBytes))
                            )
                        } catch (error: Exception) {
                            onError("Owner approval could not be signed: ${error.message ?: "unknown error"}")
                        }
                    }
                }
            )
        } catch (error: Exception) {
            onError("Owner action approval is unavailable: ${error.message ?: "unknown error"}")
        }
    }

    /**
     * Starts a one-use biometric operation. The callback receives the complete
     * owner-signed approval object; callers must persist it before dispatch.
     */
    fun signApprovalWithBiometric(
        activity: Activity,
        approvalWithoutSignature: JSONObject,
        onSigned: (JSONObject) -> Unit,
        onError: (String) -> Unit
    ) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            onError("Owner approval signing requires Android 9 or later biometric crypto support.")
            return
        }
        try {
            val registration = registration()
            check(registration.hardwareBacked) {
                "This device did not report hardware-backed owner key storage; signing is disabled."
            }
            val unsigned = JSONObject(approvalWithoutSignature.toString()).apply { remove("signature") }
            val approvalValues = JarvisOwnerApprovalCanonicalizer.toPlainObject(unsigned)
            JarvisOwnerApprovalEnvelopeValidator.validate(
                approvalValues,
                expectedOwnerId = registration.ownerId,
                expectedSigningKeyId = registration.signingKeyId
            )
            val privateKey = getOrCreateKeyPair().private
            val signature = Signature.getInstance(SIGNATURE_ALGORITHM)
            signature.initSign(privateKey)
            // Android Keystore per-use authentication requires the data update
            // after BiometricPrompt has authorized the CryptoObject.
            val approvalBytes = JarvisOwnerApprovalCanonicalizer.approvalBytes(unsigned)

            val executor: Executor = activity.mainExecutor
            val prompt = BiometricPrompt.Builder(activity)
                .setTitle("Sign JARVIS execution approval")
                .setSubtitle("Authenticate to authorize this exact bounded mission and task.")
                .setNegativeButton("Cancel", executor) { _: DialogInterface, _: Int ->
                    onError("Owner approval signing was cancelled. No approval was created.")
                }
                .build()
            prompt.authenticate(
                BiometricPrompt.CryptoObject(signature),
                CancellationSignal(),
                executor,
                object : BiometricPrompt.AuthenticationCallback() {
                    override fun onAuthenticationError(errorCode: Int, errString: CharSequence) {
                        onError("Owner authentication failed: $errString")
                    }

                    override fun onAuthenticationSucceeded(result: BiometricPrompt.AuthenticationResult) {
                        try {
                            val authenticatedSignature = result.cryptoObject?.signature
                                ?: error("Android did not return the authenticated signing operation.")
                            val signedBytes = JarvisOwnerApprovalSignatureOperation.signAfterAuthentication(
                                authenticatedSignature,
                                approvalBytes
                            )
                            val signed = JSONObject(unsigned.toString())
                                .put("signature", JarvisOwnerApprovalSignatureEncoding.encodeDerEcdsa(signedBytes))
                            onSigned(signed)
                        } catch (error: Exception) {
                            onError("Owner approval could not be signed: ${error.message ?: "unknown error"}")
                        }
                    }
                }
            )
        } catch (error: Exception) {
            onError("Owner signing is unavailable: ${error.message ?: "unknown error"}")
        }
    }

    private fun getOrCreateKeyPair(): java.security.KeyPair {
        val store = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        store.getCertificate(KEY_ALIAS)?.let { certificate ->
            val privateKey = store.getKey(KEY_ALIAS, null) as java.security.PrivateKey
            return java.security.KeyPair(certificate.publicKey, privateKey)
        }
        val generator = KeyPairGenerator.getInstance(KeyProperties.KEY_ALGORITHM_EC, ANDROID_KEYSTORE)
        generator.initialize(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_SIGN or KeyProperties.PURPOSE_VERIFY
            )
                .setAlgorithmParameterSpec(ECGenParameterSpec("secp256r1"))
                .setDigests(KeyProperties.DIGEST_SHA256)
                .setUserAuthenticationRequired(true)
                .setUserAuthenticationValidityDurationSeconds(-1)
                .setInvalidatedByBiometricEnrollment(true)
                .build()
        )
        return generator.generateKeyPair()
    }

    private fun isHardwareBacked(privateKey: java.security.PrivateKey): Boolean {
        val factory = KeyFactory.getInstance(privateKey.algorithm, ANDROID_KEYSTORE)
        val info = factory.getKeySpec(privateKey, KeyInfo::class.java)
        return info.isInsideSecureHardware
    }

    private fun unsigned32(value: BigInteger): ByteArray {
        val raw = value.toByteArray()
        val trimmed = if (raw.size > 32 && raw[0] == 0.toByte()) raw.copyOfRange(1, raw.size) else raw
        require(trimmed.size <= 32) { "Invalid P-256 public key coordinate." }
        return ByteArray(32 - trimmed.size) + trimmed
    }

    private fun sha256Hex(value: ByteArray): String =
        MessageDigest.getInstance("SHA-256").digest(value)
            .joinToString("") { "%02x".format(Locale.ROOT, it) }

    private fun base64Url(value: ByteArray): String =
        Base64.encodeToString(value, Base64.URL_SAFE or Base64.NO_WRAP or Base64.NO_PADDING)

    private companion object {
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val KEY_ALIAS = "jarvis_owner_approval_p256_v1"
        const val SIGNATURE_ALGORITHM = "SHA256withECDSA"
        const val OWNER_ID = "jarvis-owner-primary"
        val REQUIRED_FIELDS = setOf(
            "schema_version", "owner_id", "mission_id", "attempt_id", "task_id",
            "workspace_digest", "fencing_token", "command_profile", "allowed_paths",
            "resource_limits", "network_policy", "issued_at_ms", "expires_at_ms",
            "signing_key_id", "signature"
        )
    }
}

/** Python-compatible canonical JSON for the host's detached owner signature contract. */
internal object JarvisOwnerApprovalCanonicalizer {
    fun approvalBytes(unsignedApproval: JSONObject): ByteArray {
        val copy = JSONObject(unsignedApproval.toString()).apply { remove("signature") }
        return canonical(toPlainObject(copy)).toByteArray(Charsets.UTF_8)
    }

    internal fun approvalBytes(unsignedApproval: Map<String, Any?>): ByteArray =
        canonical(unsignedApproval - "signature").toByteArray(Charsets.UTF_8)

    internal fun toPlainObject(value: JSONObject): Map<String, Any?> =
        value.keys().asSequence().associateWith { key -> toPlainValue(value.get(key)) }

    internal fun toPlainValue(value: Any?): Any? = when (value) {
        null, JSONObject.NULL -> null
        is JSONObject -> toPlainObject(value)
        is JSONArray -> (0 until value.length()).map { toPlainValue(value.get(it)) }
        is Map<*, *> -> value.entries.associate { entry ->
            val key = entry.key as? String ?: error("Canonical JSON object keys must be strings.")
            key to toPlainValue(entry.value)
        }
        is Iterable<*> -> value.map { toPlainValue(it) }
        else -> value
    }

    internal fun canonical(value: Any?): String = when (value) {
        null, JSONObject.NULL -> "null"
        is JSONObject -> canonical(toPlainObject(value))
        is JSONArray -> canonical((0 until value.length()).map { toPlainValue(value.get(it)) })
        is Map<*, *> -> {
            val entries = value.entries.map { entry ->
                val key = entry.key as? String ?: error("Canonical JSON object keys must be strings.")
                key to entry.value
            }.sortedBy { it.first }
            entries.joinToString(prefix = "{", postfix = "}", separator = ",") { (key, child) ->
                quote(key) + ":" + canonical(child)
            }
        }
        is List<*> -> value.joinToString(prefix = "[", postfix = "]", separator = ",") { canonical(it) }
        is String -> quote(value)
        is Boolean -> if (value) "true" else "false"
        is Number -> {
            val longValue = value.toLong()
            require(value.toDouble().isFinite() && value.toDouble() == longValue.toDouble() &&
                kotlin.math.abs(longValue.toDouble()) <= 9_007_199_254_740_991.0) {
                "Approval JSON numbers must be safe integers."
            }
            longValue.toString()
        }
        else -> error("Unsupported value in canonical owner approval JSON.")
    }

    private fun quote(value: String): String = buildString {
        append('"')
        var index = 0
        while (index < value.length) {
            val char = value[index]
            when (char) {
                '"' -> append("\\\"")
                '\\' -> append("\\\\")
                '\b' -> append("\\b")
                '\u000C' -> append("\\f")
                '\n' -> append("\\n")
                '\r' -> append("\\r")
                '\t' -> append("\\t")
                else -> {
                    require(!char.isSurrogate() ||
                        (char.isHighSurrogate() && index + 1 < value.length && value[index + 1].isLowSurrogate())) {
                        "Approval contains an unpaired Unicode surrogate."
                    }
                    if (char.code < 0x20) append("\\u%04x".format(Locale.ROOT, char.code))
                    else append(char)
                }
            }
            if (char.isHighSurrogate()) {
                append(value[index + 1])
                index++
            }
            index++
        }
        append('"')
    }
}


/** Update and finalize an Android Keystore Signature only after biometric authorization. */
internal object JarvisOwnerApprovalSignatureOperation {
    fun signAfterAuthentication(signature: Signature, approvalBytes: ByteArray): ByteArray {
        signature.update(approvalBytes)
        return signature.sign()
    }
}
