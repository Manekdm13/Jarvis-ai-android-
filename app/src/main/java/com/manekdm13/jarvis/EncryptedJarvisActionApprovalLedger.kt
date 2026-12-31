package com.manekdm13.jarvis

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONArray
import org.json.JSONObject
import java.nio.charset.StandardCharsets
import java.security.KeyStore
import java.util.UUID
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/**
 * Keystore-encrypted, one-time approval ledger.
 *
 * Call grantAfterExplicitConfirmation only from a direct user-confirmation flow.
 * consumeIfValid is synchronized and committed before returning true, so a replay
 * cannot reuse the same grant after a process restart.
 */
internal class EncryptedJarvisActionApprovalLedger(context: Context) : JarvisActionApprovalLedger {
    private val preferences = context.applicationContext.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    fun grantAfterExplicitConfirmation(
        missionId: String,
        taskId: String,
        actionFingerprint: String,
        nowMillis: Long = System.currentTimeMillis(),
        ttlMillis: Long = DEFAULT_APPROVAL_TTL_MILLIS
    ): JarvisActionApproval = synchronized(LOCK) {
        require(missionId.isNotBlank() && taskId.isNotBlank() && actionFingerprint.isNotBlank())
        require(ttlMillis in 1L..MAX_APPROVAL_TTL_MILLIS) { "Approval lifetime exceeds the allowed limit." }
        val approvals = readApprovals()
        val approval = JarvisActionApproval(
            approvalId = UUID.randomUUID().toString(),
            missionId = missionId,
            taskId = taskId,
            actionFingerprint = actionFingerprint,
            approvedAtMillis = nowMillis,
            expiresAtMillis = nowMillis + ttlMillis
        )
        writeApprovals((approvals.filter { it.expiresAtMillis > nowMillis } + approval).takeLast(MAX_APPROVALS))
        approval
    }

    override fun consumeIfValid(
        missionId: String,
        taskId: String,
        actionFingerprint: String,
        nowMillis: Long
    ): Boolean = synchronized(LOCK) {
        if (missionId.isBlank() || taskId.isBlank() || actionFingerprint.isBlank()) return@synchronized false
        val approvals = runCatching { readApprovals() }.getOrElse { return@synchronized false }
        val index = approvals.indexOfFirst { approval ->
            approval.missionId == missionId &&
                approval.taskId == taskId &&
                approval.actionFingerprint == actionFingerprint &&
                approval.approvedAtMillis <= nowMillis &&
                approval.expiresAtMillis > nowMillis
        }
        if (index < 0) return@synchronized false
        val remaining = approvals.filterIndexed { itemIndex, _ -> itemIndex != index }
            .filter { it.expiresAtMillis > nowMillis }
        runCatching { writeApprovals(remaining) }.isSuccess
    }

    private fun readApprovals(): List<JarvisActionApproval> {
        val encrypted = preferences.readStringPreservingType(KEY_CIPHERTEXT, null) ?: return emptyList()
        val array = JSONArray(decrypt(encrypted))
        return (0 until array.length()).map { index ->
            val item = requireNotNull(array.optJSONObject(index))
            JarvisActionApproval(
                approvalId = item.getString("approvalId"),
                missionId = item.getString("missionId"),
                taskId = item.getString("taskId"),
                actionFingerprint = item.getString("actionFingerprint"),
                approvedAtMillis = item.getLong("approvedAtMillis"),
                expiresAtMillis = item.getLong("expiresAtMillis")
            )
        }
    }

    private fun writeApprovals(approvals: List<JarvisActionApproval>) {
        val array = JSONArray()
        approvals.forEach { approval ->
            array.put(JSONObject().apply {
                put("approvalId", approval.approvalId)
                put("missionId", approval.missionId)
                put("taskId", approval.taskId)
                put("actionFingerprint", approval.actionFingerprint)
                put("approvedAtMillis", approval.approvedAtMillis)
                put("expiresAtMillis", approval.expiresAtMillis)
            })
        }
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypt(array.toString())).commit()) {
            "Could not persist the encrypted action approval ledger."
        }
    }

    private fun encrypt(value: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val encrypted = cipher.doFinal(value.toByteArray(StandardCharsets.UTF_8))
        return Base64.encodeToString(iv + encrypted, Base64.NO_WRAP)
    }

    private fun decrypt(value: String): String {
        val packed = Base64.decode(value, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Approval ledger is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, JarvisAndroidKeystore.requireExistingAesKey(KEY_ALIAS), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        return String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        (keyStore.getKey(KEY_ALIAS, null) as? SecretKey)?.let { return it }
        val generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, ANDROID_KEYSTORE)
        generator.init(
            KeyGenParameterSpec.Builder(
                KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT
            )
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build()
        )
        return generator.generateKey()
    }

    private companion object {
        val LOCK = Any()
        const val PREFERENCES_NAME = "jarvis_action_approvals"
        const val KEY_CIPHERTEXT = "approvals_ciphertext_v1"
        const val KEY_ALIAS = "jarvis_action_approvals_v1"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val DEFAULT_APPROVAL_TTL_MILLIS = 120_000L
        const val MAX_APPROVAL_TTL_MILLIS = 120_000L
        const val MAX_APPROVALS = 100
    }
}
