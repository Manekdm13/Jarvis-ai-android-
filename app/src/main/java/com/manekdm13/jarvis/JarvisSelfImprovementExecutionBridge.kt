package com.manekdm13.jarvis

/**
 * Evidence returned by a repository adapter. Findings must be grounded in the
 * inspected revision; the bridge never invents a repository state.
 */
data class JarvisRepositoryInspection(
    val revision: String,
    val findings: List<JarvisImprovementFinding>,
    val evidence: String
) {
    init {
        require(revision.isNotBlank())
        require(evidence.isNotBlank())
        require(findings.map { it.id }.distinct().size == findings.size)
    }
}

data class JarvisImprovementStepExecution(
    val changedFiles: Int,
    val passedChecks: Set<String>,
    val evidence: String
) {
    init {
        require(changedFiles >= 0)
        require(evidence.isNotBlank())
    }
}

data class JarvisImprovementValidation(
    val baselineMetric: Double,
    val resultingMetric: Double,
    val regressionChecksPassed: Boolean,
    val evidence: String
)

/**
 * Platform boundary for repository operations. Implementations must use an isolated
 * working tree/branch, enforce mission budgets, and return evidence from real commands.
 * This interface deliberately has no merge, release, deployment, or production-write API.
 */
interface JarvisSelfImprovementWorkspace {
    fun inspect(mission: JarvisSelfImprovementMission): JarvisRepositoryInspection

    fun implementStep(
        mission: JarvisSelfImprovementMission,
        finding: JarvisImprovementFinding,
        step: JarvisImprovementStep,
        baseRevision: String,
        iteration: Int
    ): JarvisImprovementStepExecution

    fun validate(
        mission: JarvisSelfImprovementMission,
        finding: JarvisImprovementFinding,
        baseRevision: String,
        iteration: Int
    ): JarvisImprovementValidation
}

data class JarvisSelfImprovementExecutionResult(
    val run: JarvisImprovementRun,
    val repositoryRevision: String,
    val changedFiles: Int,
    val iterationsUsed: Int,
    val evidence: List<String>
)

/**
 * Drives the inspect -> implement -> verify -> repair loop.
 *
 * Call from a background worker on an IO dispatcher. All repository effects are
 * delegated to a constrained workspace adapter; every phase is authorized against
 * the persisted mission envelope. Consequential actions are intentionally absent.
 */
internal class JarvisSelfImprovementExecutionBridge(
    private val missions: JarvisSelfImprovementMissionAuthorizationRepository,
    private val coordinator: JarvisSelfImprovementCoordinator
) {
    fun execute(
        mission: JarvisSelfImprovementMission,
        findingId: String,
        steps: List<JarvisImprovementStep>,
        workspace: JarvisSelfImprovementWorkspace,
        approvals: JarvisActionApprovalLedger,
        nowMillis: Long? = null,
        maxIterations: Int = DEFAULT_MAX_ITERATIONS,
        timeProvider: (() -> Long)? = null
    ): JarvisSelfImprovementExecutionResult {
        val currentTimeMillis = timeProvider ?: { nowMillis ?: System.currentTimeMillis() }
        require(maxIterations in 1..MAX_ITERATIONS_LIMIT)
        require(steps.isNotEmpty())
        require(mission.approvedByUser) { "An explicitly approved mission is required." }
        check(mission.executionState == JarvisSelfImprovementExecutionState.DEDICATED_HOST_QUALIFIED) {
            "Self-improvement execution is blocked until the dedicated host is independently qualified."
        }
        require(mission.createdAtMillis <= currentTimeMillis() && mission.expiresAtMillis > currentTimeMillis()) {
            "The self-improvement mission is not currently valid."
        }

        // Approval is a trust boundary: execution may consume only a mission that was
        // persisted by the explicit approval flow before this worker was started.
        // Never turn a caller-supplied approvedByUser flag into a new authorization grant.
        val persisted = missions.findDedicatedHostQualifiedMissions(currentTimeMillis()).firstOrNull { it.id == mission.id }
            ?: error("An explicitly approved, persisted mission is required before execution.")
        require(persisted == mission) {
            "The requested mission does not exactly match its persisted approved authorization envelope."
        }

        authorize(persisted, "self_improvement.repository.inspect", JarvisAgentActionKind.INSPECT_JARVIS_SYSTEM, approvals, currentTimeMillis())
        val inspection = workspace.inspect(persisted)
        val finding = inspection.findings.firstOrNull { it.id == findingId }
            ?: error("The selected finding was not present in the inspected repository revision.")
        require(finding.domain in persisted.allowedDomains) { "The finding is outside the approved mission domains." }

        val run = coordinator.start(persisted, finding, steps)
        var current = coordinator.beginImplementation(run)
        var changedFiles = 0
        val evidence = mutableListOf("Inspected revision ${inspection.revision}: ${inspection.evidence}")
        var iteration = 0

        while (iteration < maxIterations) {
            for (step in current.steps) {
                authorize(
                    persisted,
                    "self_improvement.repository.modify",
                    JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM,
                    approvals,
                    currentTimeMillis()
                )
                val result = workspace.implementStep(
                    persisted, finding, step, inspection.revision, iteration
                )
                changedFiles += result.changedFiles
                require(changedFiles <= persisted.maxChangedFiles) {
                    "Mission file-change budget exceeded; execution stopped before further edits."
                }
                require(result.passedChecks.all { it in step.requiredChecks }) {
                    "Workspace returned a check that was not declared by the improvement step."
                }
                current = coordinator.recordStepChecks(current, step.id, result.passedChecks)
                evidence += "Iteration ${iteration + 1}, step ${step.id}: ${result.evidence}"
                require(result.passedChecks.containsAll(step.requiredChecks)) {
                    "Step ${step.id} did not pass every required check; refusing validation."
                }
            }

            authorize(
                persisted,
                "self_improvement.repository.validate",
                JarvisAgentActionKind.RUN_VALIDATION,
                approvals,
                currentTimeMillis()
            )
            current = coordinator.beginValidation(current)
            val validation = workspace.validate(persisted, finding, inspection.revision, iteration)
            evidence += "Validation iteration ${iteration + 1}: ${validation.evidence}"
            current = coordinator.recordValidation(
                current,
                validation.baselineMetric,
                validation.resultingMetric,
                validation.evidence,
                validation.regressionChecksPassed
            )
            if (current.state == JarvisImprovementState.READY_FOR_REVIEW) {
                return JarvisSelfImprovementExecutionResult(
                    current, inspection.revision, changedFiles, iteration + 1, evidence
                )
            }
            iteration += 1
        }

        current = coordinator.block(
            current,
            "Validation did not pass within the mission's configured repair-iteration limit."
        )
        return JarvisSelfImprovementExecutionResult(
            current, inspection.revision, changedFiles, iteration, evidence
        )
    }

    private fun authorize(
        mission: JarvisSelfImprovementMission,
        toolId: String,
        kind: JarvisAgentActionKind,
        approvals: JarvisActionApprovalLedger,
        nowMillis: Long
    ) {
        val stillQualified = missions.findDedicatedHostQualifiedMissions(nowMillis).firstOrNull { it.id == mission.id }
            ?: error("The self-improvement mission approval was revoked, expired, or its dedicated-host qualification was withdrawn during execution.")
        require(stillQualified == mission) {
            "The persisted self-improvement authorization changed during execution."
        }
        val action = JarvisAgentAction(
            missionId = mission.id,
            taskId = "self-improvement-${mission.id}",
            toolId = toolId,
            kind = kind,
            actionFingerprint = "sha256:${mission.id}:$toolId"
        )
        val result = JarvisAgentActionAuthorization.authorize(
            mission.authorizationScope(), action, nowMillis, approvals
        )
        check(result.decision == JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION) {
            result.reason
        }
    }

    companion object {
        const val DEFAULT_MAX_ITERATIONS = 2
        const val MAX_ITERATIONS_LIMIT = 5
    }
}
