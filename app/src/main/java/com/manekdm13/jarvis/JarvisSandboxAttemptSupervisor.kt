package com.manekdm13.jarvis

import android.content.Context
import java.security.MessageDigest

/**
 * Trusted app-process coordinator for the encrypted sandbox attempt ledger.
 *
 * Authorization is accepted only when the exact mission is already present in the
 * encrypted mission ledger and is currently runnable. Workload execution remains
 * disabled until a real OS-enforced sandbox runtime is supplied.
 */
internal class JarvisSandboxAttemptSupervisor(context: Context) {
    private val attempts = JarvisSandboxAttemptStore(context.applicationContext)
    private val missions = JarvisSelfImprovementMissionStore(context.applicationContext)

    fun create(attemptId: String): JarvisSandboxAttemptState = synchronized(LOCK) {
        val state = JarvisSandboxAttemptState.newAttempt(attemptId)
        check(attempts.create(state)) { "Could not durably create the sandbox attempt." }
        state
    }

    fun load(attemptId: String): JarvisSandboxAttemptState? = synchronized(LOCK) {
        attempts.load(attemptId)
    }

    /**
     * Bind one sandbox attempt to an explicitly approved, persisted, unexpired mission.
     * The digest covers the entire authorization envelope, not just its display title.
     */
    fun authorize(
        attemptId: String,
        mission: JarvisSelfImprovementMission,
        nowMillis: Long
    ): JarvisSandboxAttemptState = synchronized(LOCK) {
        require(mission.createdAtMillis <= nowMillis && mission.expiresAtMillis > nowMillis) {
            "The self-improvement mission is not currently valid."
        }
        val persisted = missions.findRunnable(nowMillis).firstOrNull { it.id == mission.id }
            ?: error("An explicitly approved, persisted mission is required.")
        require(persisted == mission) {
            "The requested mission does not exactly match its persisted authorization envelope."
        }
        val current = requireNotNull(attempts.load(attemptId)) { "Sandbox attempt does not exist." }
        val next = current.reduce(
            JarvisSandboxAttemptState.Event.Authorize(
                approvalVerified = true,
                scopeDigest = digestMission(mission),
                nowMillis = nowMillis,
                expiresAtMillis = mission.expiresAtMillis
            )
        )
        persist(current, next)
    }

    /**
     * Continue an attempt only while the same authorization envelope remains persisted
     * and runnable. A changed or revoked mission blocks further forward progress.
     */
    fun advance(
        attemptId: String,
        mission: JarvisSelfImprovementMission,
        nowMillis: Long,
        expectedRevision: Long,
        event: JarvisSandboxAttemptState.Event
    ): JarvisSandboxAttemptState = synchronized(LOCK) {
        require(event !is JarvisSandboxAttemptState.Event.Authorize) {
            "Use authorize() to establish the mission trust boundary."
        }
        require(event !is JarvisSandboxAttemptState.Event.CancelRequested &&
            event !is JarvisSandboxAttemptState.Event.TimedOut &&
            event !is JarvisSandboxAttemptState.Event.TeardownConfirmed &&
            event !is JarvisSandboxAttemptState.Event.TeardownFailed &&
            event !is JarvisSandboxAttemptState.Event.SupervisorLost) {
            "Use the control methods for cancellation and teardown events."
        }
        val current = requireNotNull(attempts.load(attemptId)) { "Sandbox attempt does not exist." }
        require(current.revision == expectedRevision) { "Stale sandbox attempt revision." }
        require(current.approvalScopeDigest == digestMission(mission)) {
            "The mission authorization envelope does not match this attempt."
        }
        val persisted = missions.findRunnable(nowMillis).firstOrNull { it.id == mission.id }
            ?: error("The mission was revoked or expired; forward execution is blocked.")
        require(persisted == mission) { "The persisted mission authorization changed." }
        val next = current.reduce(event, expectedRevision)
        persist(current, next)
    }

    /** Cancellation is always available, including after mission revocation. */
    fun cancel(
        attemptId: String,
        expectedRevision: Long,
        reason: String
    ): JarvisSandboxAttemptState = control(
        attemptId, expectedRevision, JarvisSandboxAttemptState.Event.CancelRequested(reason)
    )

    fun timeout(
        attemptId: String,
        expectedRevision: Long,
        reason: String = "wall_clock_timeout"
    ): JarvisSandboxAttemptState = control(
        attemptId, expectedRevision, JarvisSandboxAttemptState.Event.TimedOut(reason)
    )

    /** Only a trusted supervisor may call this after independently confirming teardown. */
    fun confirmTeardown(
        attemptId: String,
        expectedRevision: Long
    ): JarvisSandboxAttemptState = control(
        attemptId, expectedRevision, JarvisSandboxAttemptState.Event.TeardownConfirmed
    )

    fun reportTeardownFailure(
        attemptId: String,
        expectedRevision: Long,
        reason: String
    ): JarvisSandboxAttemptState = control(
        attemptId, expectedRevision, JarvisSandboxAttemptState.Event.TeardownFailed(reason)
    )

    fun reportSupervisorLost(
        attemptId: String,
        expectedRevision: Long,
        reason: String = "supervisor_lost_teardown_unknown"
    ): JarvisSandboxAttemptState = control(
        attemptId, expectedRevision, JarvisSandboxAttemptState.Event.SupervisorLost(reason)
    )

    private fun control(
        attemptId: String,
        expectedRevision: Long,
        event: JarvisSandboxAttemptState.Event
    ): JarvisSandboxAttemptState = synchronized(LOCK) {
        val current = requireNotNull(attempts.load(attemptId)) { "Sandbox attempt does not exist." }
        require(current.revision == expectedRevision) { "Stale sandbox attempt revision." }
        val next = current.reduce(event, expectedRevision)
        persist(current, next)
    }

    private fun persist(
        current: JarvisSandboxAttemptState,
        next: JarvisSandboxAttemptState
    ): JarvisSandboxAttemptState {
        check(attempts.update(current.attemptId, current.revision, next)) {
            "Sandbox attempt changed concurrently or could not be durably persisted."
        }
        return next
    }

    private fun digestMission(mission: JarvisSelfImprovementMission): String {
        val canonical = listOf(
            mission.id,
            mission.goal,
            mission.createdAtMillis.toString(),
            mission.expiresAtMillis.toString(),
            mission.maxChangedFiles.toString(),
            mission.maxBuildMinutes.toString(),
            mission.maxNetworkMegabytes.toString(),
            mission.allowedDomains.map { it.name }.sorted().joinToString(","),
            mission.allowedPaths.sorted().joinToString(",")
        ).joinToString("\n")
        val bytes = MessageDigest.getInstance("SHA-256")
            .digest(canonical.toByteArray(Charsets.UTF_8))
        return bytes.joinToString("") { byte -> "%02x".format(byte) }
    }

    private companion object {
        val LOCK = Any()
    }
}
