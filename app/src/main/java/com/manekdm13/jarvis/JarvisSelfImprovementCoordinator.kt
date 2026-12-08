package com.manekdm13.jarvis

import android.content.Context

/**
 * The durable boundary around the deterministic self-improvement state machine.
 *
 * Every accepted state transition is appended to the encrypted audit ledger before
 * the updated run is returned to the caller. If persistence fails, the caller gets
 * an exception and must not treat the transition as durable or schedule its next step.
 */
internal class JarvisSelfImprovementCoordinator(context: Context) {
    private val history = JarvisSelfImprovementRunHistoryStore(context.applicationContext)

    fun start(
        mission: JarvisSelfImprovementMission,
        finding: JarvisImprovementFinding,
        steps: List<JarvisImprovementStep>
    ): JarvisImprovementRun {
        val run = JarvisSelfImprovementEngine.start(mission, finding, steps)
        record(run, "Mission approved; improvement run created.")
        return run
    }

    fun beginImplementation(run: JarvisImprovementRun): JarvisImprovementRun =
        transition(JarvisSelfImprovementEngine.beginImplementation(run), "Implementation started.")

    fun recordStepChecks(
        run: JarvisImprovementRun,
        stepId: String,
        passedChecks: Set<String>
    ): JarvisImprovementRun {
        val updated = JarvisSelfImprovementEngine.recordStepChecks(run, stepId, passedChecks)
        record(updated, "Step $stepId recorded checks: ${passedChecks.sorted().joinToString()}.")
        return updated
    }

    fun beginValidation(run: JarvisImprovementRun): JarvisImprovementRun =
        transition(JarvisSelfImprovementEngine.beginValidation(run), "Validation started.")

    fun recordValidation(
        run: JarvisImprovementRun,
        baselineMetric: Double,
        resultingMetric: Double,
        evidence: String,
        allRegressionChecksPassed: Boolean
    ): JarvisImprovementRun {
        val updated = JarvisSelfImprovementEngine.recordValidation(
            run, baselineMetric, resultingMetric, evidence, allRegressionChecksPassed
        )
        val detail = if (updated.state == JarvisImprovementState.READY_FOR_REVIEW) {
            "Validation passed; run is ready for review. $evidence"
        } else {
            "Validation requires another repair iteration. $evidence"
        }
        record(updated, detail)
        return updated
    }

    fun block(run: JarvisImprovementRun, reason: String): JarvisImprovementRun =
        transition(JarvisSelfImprovementEngine.block(run, reason), "Run blocked: $reason")

    fun cancel(run: JarvisImprovementRun): JarvisImprovementRun =
        transition(JarvisSelfImprovementEngine.cancel(run), "Run cancelled.")

    fun historyForMission(missionId: String): List<JarvisImprovementEvent> =
        history.eventsForMission(missionId)

    private fun transition(run: JarvisImprovementRun, detail: String): JarvisImprovementRun {
        record(run, detail)
        return run
    }

    private fun record(run: JarvisImprovementRun, detail: String) {
        history.append(
            JarvisImprovementEvent(
                missionId = run.missionId,
                findingId = run.findingId,
                state = run.state,
                detail = detail,
                iteration = run.iteration
            )
        )
    }
}
