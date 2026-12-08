package com.manekdm13.jarvis

/**
 * Deterministic planning/evaluation core for the self-improvement loop.
 * Repository adapters supply evidence and execute the approved steps; this class
 * never pretends a change or test occurred without an explicit recorded result.
 */
enum class JarvisImprovementSeverity { LOW, MEDIUM, HIGH, CRITICAL }
enum class JarvisImprovementState {
    DISCOVERED, APPROVED, IMPLEMENTING, VALIDATING, ITERATING,
    READY_FOR_REVIEW, BLOCKED, CANCELLED
}

data class JarvisImprovementFinding(
    val id: String,
    val title: String,
    val domain: JarvisSelfImprovementDomain,
    val evidence: String,
    val severity: JarvisImprovementSeverity,
    val expectedImpact: Int,
    val estimatedEffort: Int,
    val regressionRisk: Int
) {
    init {
        require(id.isNotBlank() && title.isNotBlank())
        require(evidence.isNotBlank()) { "Findings without concrete evidence cannot be ranked." }
        require(expectedImpact in 1..5)
        require(estimatedEffort in 1..5)
        require(regressionRisk in 1..5)
    }

    /** Higher is better; high impact/severity wins, risk and effort reduce priority. */
    fun priorityScore(): Int =
        severityWeight(severity) * 10 + expectedImpact * 8 - estimatedEffort * 3 - regressionRisk * 5

    private fun severityWeight(value: JarvisImprovementSeverity): Int = when (value) {
        JarvisImprovementSeverity.LOW -> 1
        JarvisImprovementSeverity.MEDIUM -> 2
        JarvisImprovementSeverity.HIGH -> 3
        JarvisImprovementSeverity.CRITICAL -> 4
    }
}

data class JarvisImprovementStep(
    val id: String,
    val description: String,
    val requiredChecks: Set<String>,
    val completedChecks: Set<String> = emptySet()
) {
    init {
        require(id.isNotBlank() && description.isNotBlank())
        require(requiredChecks.isNotEmpty()) { "Every improvement step needs an explicit verification check." }
        require(completedChecks.all { it in requiredChecks })
    }

    val verified: Boolean get() = completedChecks.containsAll(requiredChecks)
}

data class JarvisImprovementRun(
    val missionId: String,
    val findingId: String,
    val state: JarvisImprovementState,
    val steps: List<JarvisImprovementStep>,
    val baselineMetric: Double? = null,
    val resultingMetric: Double? = null,
    val validationEvidence: String = "",
    val iteration: Int = 0
) {
    init {
        require(missionId.isNotBlank() && findingId.isNotBlank())
        require(steps.isNotEmpty())
        require(iteration >= 0)
    }

    val allStepsVerified: Boolean get() = steps.all { it.verified }
}

internal object JarvisSelfImprovementEngine {
    fun rankFindings(findings: List<JarvisImprovementFinding>): List<JarvisImprovementFinding> =
        findings.sortedWith(
            compareByDescending<JarvisImprovementFinding> { it.priorityScore() }
                .thenBy { it.id }
        )

    fun start(
        mission: JarvisSelfImprovementMission,
        finding: JarvisImprovementFinding,
        steps: List<JarvisImprovementStep>
    ): JarvisImprovementRun {
        require(mission.approvedByUser) { "Self-improvement requires an explicitly approved mission." }
        require(finding.domain in mission.allowedDomains) { "Finding is outside the approved mission domains." }
        require(steps.isNotEmpty())
        return JarvisImprovementRun(
            missionId = mission.id,
            findingId = finding.id,
            state = JarvisImprovementState.APPROVED,
            steps = steps
        )
    }

    fun beginImplementation(run: JarvisImprovementRun): JarvisImprovementRun {
        require(run.state == JarvisImprovementState.APPROVED)
        return run.copy(state = JarvisImprovementState.IMPLEMENTING)
    }

    fun recordStepChecks(
        run: JarvisImprovementRun,
        stepId: String,
        passedChecks: Set<String>
    ): JarvisImprovementRun {
        require(run.state == JarvisImprovementState.IMPLEMENTING || run.state == JarvisImprovementState.ITERATING)
        val target = run.steps.firstOrNull { it.id == stepId } ?: error("Unknown improvement step.")
        require(passedChecks.all { it in target.requiredChecks }) { "A check not declared by the step cannot be recorded." }
        val updated = run.steps.map { step ->
            if (step.id == stepId) step.copy(completedChecks = step.completedChecks + passedChecks) else step
        }
        return run.copy(steps = updated)
    }

    fun beginValidation(run: JarvisImprovementRun): JarvisImprovementRun {
        require(run.state == JarvisImprovementState.IMPLEMENTING || run.state == JarvisImprovementState.ITERATING)
        require(run.allStepsVerified) { "Every implementation step must have its declared checks recorded." }
        return run.copy(state = JarvisImprovementState.VALIDATING)
    }

    fun recordValidation(
        run: JarvisImprovementRun,
        baselineMetric: Double,
        resultingMetric: Double,
        evidence: String,
        allRegressionChecksPassed: Boolean
    ): JarvisImprovementRun {
        require(run.state == JarvisImprovementState.VALIDATING)
        require(baselineMetric.isFinite() && resultingMetric.isFinite())
        require(evidence.isNotBlank())
        if (!allRegressionChecksPassed) {
            return run.copy(
                state = JarvisImprovementState.ITERATING,
                baselineMetric = baselineMetric,
                resultingMetric = resultingMetric,
                validationEvidence = evidence
            )
        }
        require(resultingMetric >= baselineMetric) {
            "A measured regression cannot be marked ready for review."
        }
        return run.copy(
            state = JarvisImprovementState.READY_FOR_REVIEW,
            baselineMetric = baselineMetric,
            resultingMetric = resultingMetric,
            validationEvidence = evidence
        )
    }

    fun block(run: JarvisImprovementRun, reason: String): JarvisImprovementRun {
        require(reason.isNotBlank())
        require(run.state !in setOf(JarvisImprovementState.READY_FOR_REVIEW, JarvisImprovementState.CANCELLED))
        return run.copy(state = JarvisImprovementState.BLOCKED, validationEvidence = reason)
    }

    fun cancel(run: JarvisImprovementRun): JarvisImprovementRun =
        run.copy(state = JarvisImprovementState.CANCELLED)
}
