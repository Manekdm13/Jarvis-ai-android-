package com.manekdm13.jarvis

/**
 * Pure, side-effect-free lifecycle reducer for one Developer Studio sandbox attempt.
 * This is a control-plane contract, not an execution backend. It never starts a process.
 * The supervisor must persist each returned state before acknowledging the event.
 * Unknown teardown state is quarantined; success is impossible until teardown is confirmed.
 */
class JarvisSandboxAttemptState private constructor(
    val attemptId: String,
    val phase: Phase = Phase.CREATED,
    val revision: Long = 0L,
    val approvalScopeDigest: String? = null,
    val stagedWorkspaceDigest: String? = null,
    val sandboxId: String? = null,
    val fencingToken: String? = null,
    val candidateExitCode: Int? = null,
    val candidateEvidenceDigest: String? = null,
    val requiredChecksPassed: Boolean = false,
    val terminationReason: String? = null
) {
    init {
        require(attemptId.isNotBlank() && attemptId.length <= 128)
        require(revision >= 0L)
    }

    enum class Phase {
        CREATED, AUTHORIZED, STAGING, READY, LAUNCHING, RUNNING, TERMINATING,
        SUCCEEDED, FAILED, CANCELLED, BLOCKED, QUARANTINED
    }

    sealed interface Event {
        data class Authorize(val approvalVerified: Boolean, val scopeDigest: String,
            val nowMillis: Long, val expiresAtMillis: Long) : Event
        data object BeginStaging : Event
        data class StagingCompleted(val workspaceDigest: String) : Event
        data class LaunchAccepted(val sandboxId: String, val fencingToken: String) : Event
        data object ExecutionStarted : Event
        data class ExecutionFinished(val fencingToken: String, val exitCode: Int,
            val evidenceDigest: String, val requiredChecksPassed: Boolean) : Event
        data class CancelRequested(val reason: String) : Event
        data class TimedOut(val reason: String = "wall_clock_timeout") : Event
        data class Blocked(val reason: String) : Event
        data object TeardownConfirmed : Event
        data class TeardownFailed(val reason: String) : Event
        data class SupervisorLost(val reason: String = "supervisor_lost_teardown_unknown") : Event
    }

    /** Compare-and-swap revision rejects late callbacks from older workers. */
    fun reduce(event: Event, expectedRevision: Long = revision): JarvisSandboxAttemptState {
        require(expectedRevision == revision) { "Stale sandbox attempt revision." }
        val next = when (event) {
            is Event.Authorize -> {
                require(phase == Phase.CREATED) { "Only a new attempt can be authorized." }
                require(event.approvalVerified) { "Explicit user approval is required." }
                require(event.scopeDigest.isNotBlank()) { "Approval scope digest is required." }
                require(event.expiresAtMillis > event.nowMillis) { "Approval has expired." }
                transitioned(phase = Phase.AUTHORIZED, approvalScopeDigest = event.scopeDigest)
            }
            Event.BeginStaging -> {
                require(phase == Phase.AUTHORIZED) { "Attempt is not authorized for staging." }
                transitioned(phase = Phase.STAGING)
            }
            is Event.StagingCompleted -> {
                require(phase == Phase.STAGING) { "Attempt is not staging." }
                require(event.workspaceDigest.isNotBlank()) { "Staged workspace digest is required." }
                transitioned(phase = Phase.READY, stagedWorkspaceDigest = event.workspaceDigest)
            }
            is Event.LaunchAccepted -> {
                require(phase == Phase.READY) { "Attempt is not ready to launch." }
                require(event.sandboxId.isNotBlank() && event.fencingToken.isNotBlank()) {
                    "Runtime identity and fencing token are required."
                }
                transitioned(phase = Phase.LAUNCHING, sandboxId = event.sandboxId, fencingToken = event.fencingToken)
            }
            Event.ExecutionStarted -> {
                require(phase == Phase.LAUNCHING) { "No accepted sandbox launch is awaiting startup." }
                transitioned(phase = Phase.RUNNING)
            }
            is Event.ExecutionFinished -> {
                require(phase == Phase.RUNNING) { "Attempt is not running." }
                require(event.fencingToken == fencingToken) { "Stale or foreign sandbox fencing token." }
                require(event.exitCode >= 0) { "A process exit code cannot be negative." }
                require(event.evidenceDigest.isNotBlank()) { "Supervisor execution evidence is required." }
                transitioned(phase = Phase.TERMINATING, candidateExitCode = event.exitCode,
                    candidateEvidenceDigest = event.evidenceDigest,
                    requiredChecksPassed = event.requiredChecksPassed,
                    terminationReason = if (event.exitCode == 0 && event.requiredChecksPassed)
                        "execution_succeeded_awaiting_teardown" else "execution_failed_awaiting_teardown")
            }
            is Event.CancelRequested -> {
                require(event.reason.isNotBlank()) { "Cancellation reason is required." }
                require(phase in setOf(Phase.AUTHORIZED, Phase.STAGING, Phase.READY, Phase.LAUNCHING, Phase.RUNNING)) {
                    "Attempt cannot be cancelled from $phase."
                }
                if (phase == Phase.RUNNING || phase == Phase.LAUNCHING)
                    transitioned(phase = Phase.TERMINATING, terminationReason = "cancelled:" + event.reason)
                else transitioned(phase = Phase.CANCELLED, terminationReason = event.reason)
            }
            is Event.TimedOut -> {
                require(phase == Phase.LAUNCHING || phase == Phase.RUNNING || phase == Phase.TERMINATING) {
                    "Only an active attempt can time out."
                }
                require(event.reason.isNotBlank())
                transitioned(phase = Phase.TERMINATING, terminationReason = "timeout:" + event.reason)
            }
            is Event.Blocked -> {
                require(phase in setOf(Phase.CREATED, Phase.AUTHORIZED, Phase.STAGING, Phase.READY)) {
                    "A launched attempt cannot be marked blocked without teardown."
                }
                require(event.reason.isNotBlank())
                transitioned(phase = Phase.BLOCKED, terminationReason = event.reason)
            }
            Event.TeardownConfirmed -> {
                require(phase == Phase.TERMINATING) { "No active teardown is pending." }
                val reason = terminationReason.orEmpty()
                when {
                    reason.startsWith("cancelled:") ->
                        transitioned(phase = Phase.CANCELLED, terminationReason = reason.removePrefix("cancelled:"))
                    reason.startsWith("timeout:") ->
                        transitioned(phase = Phase.FAILED, terminationReason = reason.removePrefix("timeout:"))
                    candidateExitCode == 0 && requiredChecksPassed && !candidateEvidenceDigest.isNullOrBlank() ->
                        transitioned(phase = Phase.SUCCEEDED, terminationReason = "execution_and_teardown_verified")
                    else -> transitioned(phase = Phase.FAILED, terminationReason = "execution_or_required_checks_failed")
                }
            }
            is Event.TeardownFailed -> {
                require(phase == Phase.TERMINATING) { "No active teardown is pending." }
                require(event.reason.isNotBlank())
                transitioned(phase = Phase.QUARANTINED, terminationReason = "teardown_unconfirmed:" + event.reason)
            }
            is Event.SupervisorLost -> {
                require(phase == Phase.LAUNCHING || phase == Phase.RUNNING || phase == Phase.TERMINATING) {
                    "Supervisor loss is only meaningful for a launched attempt."
                }
                require(event.reason.isNotBlank())
                transitioned(phase = Phase.QUARANTINED, terminationReason = event.reason)
            }
        }
        return next.transitioned(revision = revision + 1L)
    }

    private fun transitioned(
        revision: Long = this.revision,
        phase: Phase = this.phase,
        approvalScopeDigest: String? = this.approvalScopeDigest,
        stagedWorkspaceDigest: String? = this.stagedWorkspaceDigest,
        sandboxId: String? = this.sandboxId,
        fencingToken: String? = this.fencingToken,
        candidateExitCode: Int? = this.candidateExitCode,
        candidateEvidenceDigest: String? = this.candidateEvidenceDigest,
        requiredChecksPassed: Boolean = this.requiredChecksPassed,
        terminationReason: String? = this.terminationReason
    ): JarvisSandboxAttemptState = JarvisSandboxAttemptState(
        attemptId = attemptId,
        phase = phase,
        revision = revision,
        approvalScopeDigest = approvalScopeDigest,
        stagedWorkspaceDigest = stagedWorkspaceDigest,
        sandboxId = sandboxId,
        fencingToken = fencingToken,
        candidateExitCode = candidateExitCode,
        candidateEvidenceDigest = candidateEvidenceDigest,
        requiredChecksPassed = requiredChecksPassed,
        terminationReason = terminationReason
    )

    companion object {
        fun newAttempt(attemptId: String): JarvisSandboxAttemptState =
            JarvisSandboxAttemptState(attemptId = attemptId)

        /** Rehydrate a trusted, authenticated ledger snapshot; callers cannot mutate fields. */
        internal fun restore(
            attemptId: String,
            phase: Phase,
            revision: Long,
            approvalScopeDigest: String?,
            stagedWorkspaceDigest: String?,
            sandboxId: String?,
            fencingToken: String?,
            candidateExitCode: Int?,
            candidateEvidenceDigest: String?,
            requiredChecksPassed: Boolean,
            terminationReason: String?
        ): JarvisSandboxAttemptState {
            require(revision >= 0L)
            require(attemptId.isNotBlank() && attemptId.length <= 128)
            require(phase == Phase.CREATED || phase == Phase.BLOCKED ||
                !approvalScopeDigest.isNullOrBlank()) {
                "Every non-initial, non-blocked attempt must retain its approval scope."
            }
            require(stagedWorkspaceDigest.isNullOrBlank() ||
                !approvalScopeDigest.isNullOrBlank()) {
                "A staged workspace cannot exist without an approval scope."
            }
            val hasSandboxId = !sandboxId.isNullOrBlank()
            val hasFence = !fencingToken.isNullOrBlank()
            require(hasSandboxId == hasFence) {
                "Sandbox identity and fencing token must be present together."
            }
            require(!hasSandboxId || !stagedWorkspaceDigest.isNullOrBlank()) {
                "A sandbox identity requires a staged workspace digest."
            }
            require(phase !in setOf(
                Phase.READY, Phase.LAUNCHING, Phase.RUNNING, Phase.TERMINATING,
                Phase.SUCCEEDED, Phase.FAILED, Phase.QUARANTINED
            ) || !stagedWorkspaceDigest.isNullOrBlank()) {
                "This lifecycle phase requires a staged workspace digest."
            }
            require(phase !in setOf(
                Phase.LAUNCHING, Phase.RUNNING, Phase.TERMINATING,
                Phase.SUCCEEDED, Phase.FAILED, Phase.QUARANTINED
            ) || (hasSandboxId && hasFence)) {
                "This lifecycle phase requires a sandbox identity and fencing token."
            }
            require(phase != Phase.TERMINATING || !terminationReason.isNullOrBlank()) {
                "A terminating attempt must retain its termination reason."
            }
            require(phase !in setOf(
                Phase.SUCCEEDED, Phase.FAILED, Phase.CANCELLED, Phase.BLOCKED, Phase.QUARANTINED
            ) || !terminationReason.isNullOrBlank()) {
                "A terminal or quarantined attempt must retain its outcome reason."
            }
            require(candidateExitCode == null || candidateExitCode >= 0) {
                "A candidate exit code cannot be negative."
            }
            require(candidateExitCode == null || !candidateEvidenceDigest.isNullOrBlank()) {
                "A candidate exit code requires supervisor evidence."
            }
            require(!requiredChecksPassed || candidateExitCode == 0) {
                "Required checks cannot pass for a missing or non-zero candidate exit."
            }
            require(phase != Phase.SUCCEEDED ||
                (candidateExitCode == 0 && requiredChecksPassed &&
                    !candidateEvidenceDigest.isNullOrBlank() && hasSandboxId)) {
                "Success requires zero exit, passed checks, evidence, and sandbox identity."
            }
            require(phase != Phase.QUARANTINED || !terminationReason.isNullOrBlank()) {
                "Quarantine requires an explicit reason."
            }
            return JarvisSandboxAttemptState(
                attemptId, phase, revision, approvalScopeDigest, stagedWorkspaceDigest,
                sandboxId, fencingToken, candidateExitCode, candidateEvidenceDigest,
                requiredChecksPassed, terminationReason
            )
        }
    }
}
