package com.manekdm13.jarvis

import android.annotation.SuppressLint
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

enum class JarvisTaskStatus { PLANNED, IN_PROGRESS, WAITING_FOR_APPROVAL, COMPLETED, FAILED, CANCELLED }

data class JarvisTask(
    val id: String,
    val title: String,
    val status: JarvisTaskStatus,
    val createdAt: Long,
    val updatedAt: Long,
    val notes: String = "",
    val planId: String? = null,
    val approvalGranted: Boolean = false,
    val executionLeaseUntilMillis: Long = 0L,
    val executionLeaseToken: String? = null,
    val executionLeaseOwnerId: String? = null
)

/**
 * Keystore-encrypted durable task ledger.
 * WorkManager stores only an opaque task ID; goals and results remain encrypted here.
 */
class JarvisTaskEngine(context: Context) {
    var loadError: String? = null
        private set

    private val preferences = context.applicationContext.getSharedPreferences(PREFERENCES_NAME, Context.MODE_PRIVATE)

    @SuppressLint("ApplySharedPref") // Synchronous removal prevents legacy plaintext surviving a completed migration.
    fun load(): List<JarvisTask> = synchronized(CLAIM_LOCK) {
        val encrypted = preferences.getString(KEY_CIPHERTEXT, null)
        loadError = null
        if (!encrypted.isNullOrBlank()) {
            return@synchronized try {
                decode(decrypt(encrypted))
            } catch (_: Exception) {
                loadError = "The encrypted task ledger could not be opened. Stored data was preserved."
                emptyList()
            }
        }

        // Migrate legacy data only after successful decode and encrypted persistence.
        val legacy = preferences.getString(KEY_LEGACY_TASKS, null) ?: return@synchronized emptyList()
        val migrated = try {
            decode(legacy)
        } catch (_: Exception) {
            loadError = "The legacy task ledger could not be read. Original data was preserved."
            return@synchronized emptyList()
        }
        if (migrated.isNotEmpty()) {
            try {
                save(migrated)
            } catch (_: Exception) {
                loadError = "The legacy task ledger could not be encrypted. Original data was preserved."
                return@synchronized emptyList()
            }
        }
        preferences.edit().remove(KEY_LEGACY_TASKS).commit()
        migrated
    }

    fun create(title: String, notes: String = ""): JarvisTask = synchronized(CLAIM_LOCK) {
        require(title.isNotBlank()) { "Task title cannot be blank." }
        val now = System.currentTimeMillis()
        val task = JarvisTask(UUID.randomUUID().toString(), title.trim(), JarvisTaskStatus.PLANNED, now, now, notes.trim())
        save((loadForMutation() + task).takeLast(MAX_TASKS))
        task
    }

    fun createPlan(title: String, stepLines: List<String>): List<JarvisTask> = synchronized(CLAIM_LOCK) {
        require(title.isNotBlank()) { "Plan title cannot be blank." }
        val steps = stepLines.map { line ->
            line.trim().replace(Regex("^([0-9]+[.)]|[-*•])\\s*"), "").trim()
        }.filter { it.length >= 3 }.distinct().take(20)
        require(steps.isNotEmpty()) { "The plan must contain at least one actionable step." }
        val planId = UUID.randomUUID().toString()
        val now = System.currentTimeMillis()
        val created = steps.mapIndexed { index, step ->
            JarvisTask(
                id = UUID.randomUUID().toString(),
                title = step,
                status = JarvisTaskStatus.PLANNED,
                createdAt = now + index,
                updatedAt = now + index,
                notes = "Plan: ${title.trim()}",
                planId = planId
            )
        }
        save((loadForMutation() + created).takeLast(MAX_TASKS))
        created
    }

    fun updateStatus(id: String, status: JarvisTaskStatus, notes: String? = null): JarvisTask? = synchronized(CLAIM_LOCK) {
        var updatedTask: JarvisTask? = null
        val updated = loadForMutation().map { task ->
            if (task.id != id || task.status == JarvisTaskStatus.COMPLETED ||
                task.status == JarvisTaskStatus.FAILED || task.status == JarvisTaskStatus.CANCELLED
            ) task else task.copy(
                status = status,
                updatedAt = System.currentTimeMillis(),
                notes = notes?.trim() ?: task.notes,
                approvalGranted = if (status == JarvisTaskStatus.IN_PROGRESS) task.approvalGranted else false,
                executionLeaseUntilMillis = 0L,
                executionLeaseToken = null,
                executionLeaseOwnerId = null
            ).also { updatedTask = it }
        }
        if (updatedTask != null) save(updated)
        updatedTask
    }

    /**
     * Pause all network-backed work when the owner selects Offline-only.
     * Clears its one-time approval and execution lease so it cannot silently
     * resume when online mode is selected later.
     */
    fun pauseInProgressForOffline(): List<String> = synchronized(CLAIM_LOCK) {
        val tasks = loadForMutation()
        val active = tasks.filter { it.status == JarvisTaskStatus.IN_PROGRESS }
        if (active.isEmpty()) return@synchronized emptyList()
        val activeIds = active.map { it.id }.toSet()
        val now = System.currentTimeMillis()
        save(tasks.map { task ->
            if (task.id in activeIds) {
                task.copy(
                    status = JarvisTaskStatus.PLANNED,
                    updatedAt = now,
                    notes = "Paused in Offline-only mode. Its one-time approval and execution lease were cleared; review and start it again when ready.",
                    approvalGranted = false,
                    executionLeaseUntilMillis = 0L,
                    executionLeaseToken = null,
                    executionLeaseOwnerId = null
                )
            } else task
        })
        active.map { it.id }
    }

    /** Persist explicit one-time approval for preparation of a consequential task. */
    fun approveForExecution(id: String): JarvisTask? = synchronized(CLAIM_LOCK) {
        var approved: JarvisTask? = null
        val updated = loadForMutation().map { task ->
            if (task.id != id || task.status != JarvisTaskStatus.WAITING_FOR_APPROVAL) task else task.copy(
                status = JarvisTaskStatus.IN_PROGRESS,
                approvalGranted = true,
                updatedAt = System.currentTimeMillis(),
                executionLeaseUntilMillis = 0L,
                executionLeaseToken = null,
                executionLeaseOwnerId = null
            ).also { approved = it }
        }
        if (approved != null) save(updated)
        approved
    }

    /**
     * Atomically checks the persisted run state before the worker starts. A sensitive
     * task cannot be started by directly enqueueing WorkManager without user approval.
     */
    /** Compatibility helper for existing tests and callers that only need a claim result. */
    fun claimForExecution(id: String, nowMillis: Long = System.currentTimeMillis()): Boolean =
        claimExecutionLease(id, nowMillis) != null

    /**
     * Atomically claims the task and returns a unique lease token.
     * Completion/release must present this token so an expired worker cannot
     * overwrite the result of a newer worker that reclaimed the task.
     */
    fun claimExecutionLease(
        id: String,
        nowMillis: Long = System.currentTimeMillis(),
        ownerId: String? = null
    ): String? = synchronized(CLAIM_LOCK) {
            val tasks = loadForMutation()
            val task = tasks.firstOrNull { it.id == id } ?: return@synchronized null
            if (task.status != JarvisTaskStatus.IN_PROGRESS) return@synchronized null
            if (ownerId != null) require(ownerId.isNotBlank()) { "Execution owner ID cannot be blank." }
            if (task.executionLeaseUntilMillis > nowMillis) {
                // WorkManager reuses the same request UUID when recovering an interrupted worker.
                // Adopt legacy ownerless leases once during upgrade, then restrict resumption to that request.
                if (ownerId == null ||
                    (task.executionLeaseOwnerId != null && task.executionLeaseOwnerId != ownerId)
                ) return@synchronized null
                val existingToken = task.executionLeaseToken ?: return@synchronized null
                save(tasks.map { current ->
                    if (current.id == id) current.copy(
                        executionLeaseUntilMillis = nowMillis + EXECUTION_LEASE_DURATION_MS,
                        executionLeaseOwnerId = ownerId,
                        updatedAt = nowMillis
                    ) else current
                })
                return@synchronized existingToken
            }
            if (JarvisTaskApprovalPolicy.requiresApproval(task.title + " " + task.notes) && !task.approvalGranted) {
                save(tasks.map { current ->
                    if (current.id == id) current.copy(
                        status = JarvisTaskStatus.WAITING_FOR_APPROVAL,
                        updatedAt = nowMillis,
                        executionLeaseUntilMillis = 0L,
                        executionLeaseToken = null,
                        executionLeaseOwnerId = null
                    ) else current
                })
                return@synchronized null
            }
            val token = UUID.randomUUID().toString()
            save(tasks.map { current ->
                if (current.id == id) current.copy(
                    executionLeaseUntilMillis = nowMillis + EXECUTION_LEASE_DURATION_MS,
                    executionLeaseToken = token,
                    executionLeaseOwnerId = ownerId,
                    updatedAt = nowMillis
                ) else current
            })
            token
        }

    fun releaseExecutionLease(id: String, leaseToken: String): Boolean = synchronized(CLAIM_LOCK) {
        val tasks = loadForMutation()
        val task = tasks.firstOrNull { it.id == id } ?: return@synchronized false
        if (task.status != JarvisTaskStatus.IN_PROGRESS || task.executionLeaseUntilMillis == 0L ||
            leaseToken.isBlank() || task.executionLeaseToken != leaseToken
        ) return@synchronized false
        save(tasks.map { current ->
            if (current.id == id) current.copy(
                executionLeaseUntilMillis = 0L,
                executionLeaseToken = null,
                executionLeaseOwnerId = null
            ) else current
        })
        true
    }

    /** Renew an active lease only for the same WorkManager request and fencing token. */
    fun renewExecutionLease(
        id: String,
        ownerId: String,
        leaseToken: String,
        nowMillis: Long = System.currentTimeMillis()
    ): Boolean = synchronized(CLAIM_LOCK) {
        val tasks = loadForMutation()
        val task = tasks.firstOrNull { it.id == id } ?: return@synchronized false
        if (task.status != JarvisTaskStatus.IN_PROGRESS ||
            task.executionLeaseOwnerId != ownerId ||
            task.executionLeaseToken != leaseToken ||
            task.executionLeaseUntilMillis <= nowMillis
        ) return@synchronized false
        save(tasks.map { current ->
            if (current.id == id) current.copy(
                executionLeaseUntilMillis = nowMillis + EXECUTION_LEASE_DURATION_MS,
                updatedAt = nowMillis
            ) else current
        })
        true
    }

    /** Completion/failure may not overwrite cancellation or a newer worker's lease. */
    fun finishIfInProgress(
        id: String,
        status: JarvisTaskStatus,
        notes: String? = null,
        leaseToken: String,
        nowMillis: Long = System.currentTimeMillis()
    ): Boolean = synchronized(CLAIM_LOCK) {
        require(status == JarvisTaskStatus.COMPLETED || status == JarvisTaskStatus.FAILED)
        require(leaseToken.isNotBlank()) { "Execution lease token cannot be blank." }
        var changed = false
        val updated = loadForMutation().map { task ->
            if (task.id != id || task.status != JarvisTaskStatus.IN_PROGRESS ||
                task.executionLeaseToken != leaseToken ||
                task.executionLeaseUntilMillis <= nowMillis
            ) task else task.copy(
                status = status,
                updatedAt = System.currentTimeMillis(),
                notes = notes?.trim() ?: task.notes,
                approvalGranted = false,
                executionLeaseUntilMillis = 0L,
                executionLeaseToken = null,
                executionLeaseOwnerId = null
            ).also { changed = true }
        }
        if (changed) save(updated)
        changed
    }

    fun delete(id: String) = synchronized(CLAIM_LOCK) { save(loadForMutation().filterNot { it.id == id }) }

    /** Mutations must never interpret an unreadable ledger as an empty task list. */
    private fun loadForMutation(): List<JarvisTask> {
        val tasks = load()
        check(loadError == null) { loadError ?: "Task ledger is unavailable; refusing to modify stored data." }
        return tasks
    }

    private fun decode(raw: String): List<JarvisTask> {
        val array = JSONArray(raw)
        val decoded = (0 until array.length()).map { index ->
            val item = requireNotNull(array.optJSONObject(index)) {
                "Task ledger entry at index $index is not an object."
            }
            val id = item.optString("id").trim()
            val title = item.optString("title").trim()
            require(id.isNotEmpty()) { "Task ledger entry at index $index has no ID." }
            require(title.isNotEmpty()) { "Task ledger entry at index $index has no title." }
            val statusName = item.optString("status").trim()
            require(statusName.isNotEmpty()) { "Task ledger entry $id has no status." }
            val status = try {
                JarvisTaskStatus.valueOf(statusName)
            } catch (error: IllegalArgumentException) {
                throw IllegalArgumentException("Task ledger entry $id has an unknown status.", error)
            }
            JarvisTask(
                id = id,
                title = title,
                status = status,
                createdAt = item.optLong("createdAt"),
                updatedAt = item.optLong("updatedAt"),
                notes = item.optString("notes"),
                planId = item.optString("planId").takeIf { it.isNotBlank() },
                approvalGranted = item.optBoolean("approvalGranted", false),
                executionLeaseUntilMillis = item.optLong("executionLeaseUntilMillis", 0L),
                executionLeaseToken = item.optString("executionLeaseToken").takeIf { it.isNotBlank() },
                executionLeaseOwnerId = item.optString("executionLeaseOwnerId").takeIf { it.isNotBlank() }
            )
        }
        require(decoded.map { it.id }.distinct().size == decoded.size) {
            "Task ledger contains duplicate IDs."
        }
        return decoded
    }

    private fun save(tasks: List<JarvisTask>) = synchronized(CLAIM_LOCK) {
        check(loadError == null) { loadError ?: "Task ledger is unavailable; refusing to overwrite stored data." }
        val array = JSONArray()
        tasks.forEach { task ->
            array.put(JSONObject().apply {
                put("id", task.id)
                put("title", task.title)
                put("status", task.status.name)
                put("createdAt", task.createdAt)
                put("updatedAt", task.updatedAt)
                put("notes", task.notes)
                put("planId", task.planId ?: "")
                put("approvalGranted", task.approvalGranted)
                put("executionLeaseUntilMillis", task.executionLeaseUntilMillis)
                put("executionLeaseToken", task.executionLeaseToken ?: "")
                put("executionLeaseOwnerId", task.executionLeaseOwnerId ?: "")
            })
        }
        val encrypted = encrypt(array.toString())
        check(preferences.edit().putString(KEY_CIPHERTEXT, encrypted).remove(KEY_LEGACY_TASKS).commit()) {
            "Could not persist encrypted JARVIS task ledger."
        }
    }

    private fun encrypt(plainText: String): String {
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey())
        val iv = requireNotNull(cipher.iv)
        val ciphertext = cipher.doFinal(plainText.toByteArray(StandardCharsets.UTF_8))
        val packed = ByteArray(iv.size + ciphertext.size)
        System.arraycopy(iv, 0, packed, 0, iv.size)
        System.arraycopy(ciphertext, 0, packed, iv.size, ciphertext.size)
        return Base64.encodeToString(packed, Base64.NO_WRAP)
    }

    private fun decrypt(encoded: String): String {
        val packed = Base64.decode(encoded, Base64.NO_WRAP)
        require(packed.size > IV_LENGTH) { "Stored task ledger is incomplete." }
        val iv = packed.copyOfRange(0, IV_LENGTH)
        val ciphertext = packed.copyOfRange(IV_LENGTH, packed.size)
        val cipher = Cipher.getInstance(TRANSFORMATION)
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), GCMParameterSpec(TAG_LENGTH_BITS, iv))
        return String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8)
    }

    private fun getOrCreateKey(): SecretKey {
        val keyStore = KeyStore.getInstance(ANDROID_KEYSTORE).apply { load(null) }
        val existing = keyStore.getKey(KEY_ALIAS, null) as? SecretKey
        if (existing != null) return existing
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
        val CLAIM_LOCK = Any()
        const val EXECUTION_LEASE_DURATION_MS = 30 * 60 * 1000L
        const val PREFERENCES_NAME = "jarvis_task_ledger"
        const val KEY_CIPHERTEXT = "tasks_ciphertext_v2"
        const val KEY_LEGACY_TASKS = "tasks_v1"
        const val KEY_ALIAS = "jarvis_task_ledger_v2"
        const val ANDROID_KEYSTORE = "AndroidKeyStore"
        const val TRANSFORMATION = "AES/GCM/NoPadding"
        const val IV_LENGTH = 12
        const val TAG_LENGTH_BITS = 128
        const val MAX_TASKS = 250
    }
}
