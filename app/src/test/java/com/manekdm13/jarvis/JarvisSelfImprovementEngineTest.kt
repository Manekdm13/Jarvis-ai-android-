package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementEngineTest {
    private val mission = JarvisSelfImprovementMission(
        id = "mission", goal = "Improve JARVIS", approvedByUser = true,
        createdAtMillis = 1L, expiresAtMillis = 100_000L
    )
    private fun finding(
        id: String,
        severity: JarvisImprovementSeverity,
        impact: Int,
        effort: Int,
        risk: Int
    ) = JarvisImprovementFinding(
        id, "Finding $id", JarvisSelfImprovementDomain.INTELLIGENCE,
        "CI regression evidence for $id", severity, impact, effort, risk
    )
    private fun step() = JarvisImprovementStep(
        "step-1", "Implement and test change", setOf("unit", "build", "regression")
    )

    @Test
    fun findingsAreEvidenceBackedAndRankedByImpactSeverityAndRisk() {
        val high = finding("high", JarvisImprovementSeverity.HIGH, 5, 2, 1)
        val criticalRisky = finding("critical", JarvisImprovementSeverity.CRITICAL, 5, 5, 5)
        val ranked = JarvisSelfImprovementEngine.rankFindings(listOf(high, criticalRisky))
        assertEquals("high", ranked.first().id)
    }

    @Test(expected = IllegalArgumentException::class)
    fun findingWithoutEvidenceIsRejected() {
        JarvisImprovementFinding(
            "id", "No evidence", JarvisSelfImprovementDomain.INTELLIGENCE, "",
            JarvisImprovementSeverity.HIGH, 5, 1, 1
        )
    }

    @Test(expected = IllegalArgumentException::class)
    fun unapprovedMissionCannotStartSelfImprovement() {
        JarvisSelfImprovementEngine.start(
            mission.copy(approvedByUser = false), finding("f", JarvisImprovementSeverity.HIGH, 4, 2, 1),
            listOf(step())
        )
    }

    @Test(expected = IllegalArgumentException::class)
    fun findingOutsideApprovedDomainCannotStart() {
        val limited = mission.copy(allowedDomains = setOf(JarvisSelfImprovementDomain.VOICE))
        JarvisSelfImprovementEngine.start(
            limited, finding("f", JarvisImprovementSeverity.HIGH, 4, 2, 1), listOf(step())
        )
    }

    @Test
    fun runRequiresChecksBeforeValidationAndRegressionEvidenceBeforeReview() {
        val initial = JarvisSelfImprovementEngine.start(
            mission, finding("f", JarvisImprovementSeverity.HIGH, 4, 2, 1), listOf(step())
        )
        val implementing = JarvisSelfImprovementEngine.beginImplementation(initial)
        assertFalse(implementing.allStepsVerified)
        val checked = JarvisSelfImprovementEngine.recordStepChecks(
            implementing, "step-1", setOf("unit", "build", "regression")
        )
        assertTrue(checked.allStepsVerified)
        val validating = JarvisSelfImprovementEngine.beginValidation(checked)
        val ready = JarvisSelfImprovementEngine.recordValidation(
            validating, 90.0, 95.0, "CI run and benchmark evidence", true
        )
        assertEquals(JarvisImprovementState.READY_FOR_REVIEW, ready.state)
        assertEquals(90.0, ready.baselineMetric!!, 0.0)
        assertEquals(95.0, ready.resultingMetric!!, 0.0)
    }

    @Test
    fun failedRegressionChecksReturnRunToIterationRatherThanSuccess() {
        val started = JarvisSelfImprovementEngine.start(
            mission, finding("f", JarvisImprovementSeverity.MEDIUM, 3, 2, 2), listOf(step())
        )
        val checked = JarvisSelfImprovementEngine.recordStepChecks(
            JarvisSelfImprovementEngine.beginImplementation(started), "step-1",
            setOf("unit", "build", "regression")
        )
        val result = JarvisSelfImprovementEngine.recordValidation(
            JarvisSelfImprovementEngine.beginValidation(checked),
            100.0, 80.0, "Regression suite failed", false
        )
        assertEquals(JarvisImprovementState.ITERATING, result.state)
        assertEquals(1, result.iteration)
    }

    @Test
    fun measuredMetricRegressionReturnsRunToIterationEvenIfChecksWereReportedPassing() {
        val started = JarvisSelfImprovementEngine.start(
            mission, finding("f", JarvisImprovementSeverity.MEDIUM, 3, 2, 2), listOf(step())
        )
        val checked = JarvisSelfImprovementEngine.recordStepChecks(
            JarvisSelfImprovementEngine.beginImplementation(started), "step-1",
            setOf("unit", "build", "regression")
        )
        val result = JarvisSelfImprovementEngine.recordValidation(
            JarvisSelfImprovementEngine.beginValidation(checked),
            100.0, 99.0, "Measured benchmark regression", true
        )
        assertEquals(JarvisImprovementState.ITERATING, result.state)
        assertEquals(1, result.iteration)
    }

    @Test
    fun cancellingAndBlockingAreExplicitStates() {
        val started = JarvisSelfImprovementEngine.start(
            mission, finding("f", JarvisImprovementSeverity.LOW, 1, 1, 1), listOf(step())
        )
        assertEquals(JarvisImprovementState.CANCELLED, JarvisSelfImprovementEngine.cancel(started).state)
        assertEquals(JarvisImprovementState.BLOCKED, JarvisSelfImprovementEngine.block(started, "Missing repository access").state)
    }
}
