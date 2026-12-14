package com.manekdm13.jarvis

import android.content.Context
import org.json.JSONArray
import org.json.JSONObject

/**
 * Encrypted, revision-fenced sandbox attempt ledger.
 *
 * This ledger stores control-plane state only. It does not launch, signal, or inspect
 * processes. All reads/writes occur in the app process; callers must route isolated
 * process results back through the trusted app-process supervisor.
 */
internal class JarvisSandboxAttemptStore(context: Context) {
    private val encrypted = JarvisEncryptedPreferences(
        context = context.applicationContext,
        preferencesName = PREFERENCES_NAME,
        keyAlias = KEY_ALIAS
    )

    var loadError: String? = null
        private set

    fun load(attemptId: String): JarvisSandboxAttemptState? = synchronized(LOCK) {
        validateId(attemptId)
        loadError = null
        val index = readIndex()
        if (attemptId !in index) return@synchronized null
        val raw = try {
            encrypted.getString(stateKey(attemptId), null)
        } catch (_: Exception) {
            failClosed("The encrypted sandbox attempt snapshot could not be decrypted; stored data was preserved.")
        } ?: return@synchronized failClosed("Indexed sandbox attempt snapshot is missing.")
        try {
            decode(raw).also {
                require(it.attemptId == attemptId) { "Sandbox attempt ID does not match its ledger key." }
            }
        } catch (_: Exception) {
            failClosed("The encrypted sandbox attempt snapshot is invalid; stored data was preserved.")
        }
    }

    fun loadAll(): List<JarvisSandboxAttemptState> = synchronized(LOCK) {
        loadError = null
        val ids = readIndex()
        ids.mapNotNull { id ->
            val raw = try {
                encrypted.getString(stateKey(id), null)
            } catch (_: Exception) {
                return@mapNotNull failClosed("An encrypted sandbox attempt snapshot could not be decrypted; stored data was preserved.")
            } ?: return@mapNotNull failClosed("Indexed sandbox attempt snapshot is missing.")
            try {
                decode(raw).also { require(it.attemptId == id) }
            } catch (_: Exception) {
                return@mapNotNull failClosed("The encrypted sandbox attempt ledger is invalid; stored data was preserved.")
            }
        }
    }

    /** Create is idempotency-safe: an existing ID is never silently overwritten. */
    fun create(state: JarvisSandboxAttemptState): Boolean = synchronized(LOCK) {
        validateId(state.attemptId)
        require(state.phase == JarvisSandboxAttemptState.Phase.CREATED && state.revision == 0L) {
            "A new ledger entry must begin at CREATED revision zero."
        }
        val ids = readIndex()
        check(loadError == null) { loadError ?: "Sandbox ledger is unavailable." }
        require(state.attemptId !in ids) { "Sandbox attempt ID already exists." }
        require(ids.size < MAX_ATTEMPTS) { "Sandbox attempt ledger is full." }
        writeSnapshot(state, ids + state.attemptId)
    }

    /**
     * Compare-and-swap update. The next snapshot must be exactly one revision ahead.
     * A stale supervisor cannot overwrite a newer state or recreate a missing entry.
     */
    fun update(
        attemptId: String,
        expectedRevision: Long,
        next: JarvisSandboxAttemptState
    ): Boolean = synchronized(LOCK) {
        validateId(attemptId)
        require(expectedRevision >= 0L)
        require(next.attemptId == attemptId) { "Attempt identity cannot change." }
        require(next.revision == expectedRevision + 1L) { "Attempt revision must advance exactly once." }
        val current = load(attemptId) ?: return@synchronized false
        check(loadError == null) { loadError ?: "Sandbox ledger is unavailable." }
        if (current.revision != expectedRevision) return@synchronized false
        writeSnapshot(next, readIndex())
    }

    private fun writeSnapshot(state: JarvisSandboxAttemptState, ids: List<String>): Boolean {
        val index = JSONArray().apply { ids.forEach { put(it) } }.toString()
        return encrypted.putStrings(
            mapOf(
                INDEX_KEY to index,
                stateKey(state.attemptId) to encode(state)
            )
        )
    }

    private fun readIndex(): List<String> {
        val raw = try {
            encrypted.getString(INDEX_KEY, null)
        } catch (_: Exception) {
            failClosed("The encrypted sandbox attempt index could not be decrypted; stored data was preserved.")
        } ?: return emptyList()
        return try {
            val array = JSONArray(raw)
            require(array.length() <= MAX_ATTEMPTS)
            val ids = (0 until array.length()).map { array.getString(it).also(::validateId) }
            require(ids.distinct().size == ids.size) { "Sandbox ledger contains duplicate IDs." }
            ids
        } catch (_: Exception) {
            failClosed("The encrypted sandbox attempt index is invalid; stored data was preserved.")
        }
    }

    private fun encode(state: JarvisSandboxAttemptState): String = JSONObject().apply {
        put("attemptId", state.attemptId)
        put("phase", state.phase.name)
        put("revision", state.revision)
        put("approvalScopeDigest", state.approvalScopeDigest)
        put("stagedWorkspaceDigest", state.stagedWorkspaceDigest)
        put("sandboxId", state.sandboxId)
        put("fencingToken", state.fencingToken)
        put("candidateExitCode", state.candidateExitCode)
        put("candidateEvidenceDigest", state.candidateEvidenceDigest)
        put("requiredChecksPassed", state.requiredChecksPassed)
        put("terminationReason", state.terminationReason)
    }.toString()

    private fun decode(raw: String): JarvisSandboxAttemptState {
        val item = JSONObject(raw)
        return JarvisSandboxAttemptState.restore(
            attemptId = item.getString("attemptId"),
            phase = JarvisSandboxAttemptState.Phase.valueOf(item.getString("phase")),
            revision = item.getLong("revision"),
            approvalScopeDigest = item.optString("approvalScopeDigest").takeIf { it.isNotBlank() },
            stagedWorkspaceDigest = item.optString("stagedWorkspaceDigest").takeIf { it.isNotBlank() },
            sandboxId = item.optString("sandboxId").takeIf { it.isNotBlank() },
            fencingToken = item.optString("fencingToken").takeIf { it.isNotBlank() },
            candidateExitCode = if (item.isNull("candidateExitCode")) null else item.getInt("candidateExitCode"),
            candidateEvidenceDigest = item.optString("candidateEvidenceDigest").takeIf { it.isNotBlank() },
            requiredChecksPassed = item.getBoolean("requiredChecksPassed"),
            terminationReason = item.optString("terminationReason").takeIf { it.isNotBlank() }
        )
    }

    private fun validateId(attemptId: String) {
        require(attemptId.matches(Regex("[A-Za-z0-9_-]{1,128}"))) {
            "Sandbox attempt ID must be a bounded opaque identifier."
        }
    }

    private fun <T> failClosed(message: String): T {
        loadError = message
        throw IllegalStateException(message)
    }

    private fun stateKey(attemptId: String) = "attempt_v1_$attemptId"

    private companion object {
        val LOCK = Any()
        const val PREFERENCES_NAME = "jarvis_sandbox_attempt_ledger"
        const val KEY_ALIAS = "jarvis_sandbox_attempt_ledger_v1"
        const val INDEX_KEY = "attempt_index_v1"
        const val MAX_ATTEMPTS = 100
    }
}
