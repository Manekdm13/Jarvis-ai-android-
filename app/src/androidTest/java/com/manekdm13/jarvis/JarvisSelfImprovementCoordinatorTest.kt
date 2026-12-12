package com.manekdm13.jarvis

import android.content.Context
import androidx.test.core.app.ApplicationProvider
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisSelfImprovementCoordinatorTest {
    private val context: Context = ApplicationProvider.getApplicationContext()
    private val historyPreferences get() = context.getSharedPreferences(
        "jarvis_self_improvement_history", Context.MODE_PRIVATE
    )

    @After
    fun clearHistory() {
        historyPreferences.edit().clear().commit()
    }

    private fun mission(id: String = "coordinator-mission") = JarvisSelfImprovementMission(
        id = id,
        goal = "Improve JARVIS safely",
        approvedByUser = true,
        createdAtMillis = 1L,
        expiresAtMillis = 100_000L
    )

    private fun finding() = JarvisImprovementFinding(
        id = "finding-1",
        title = "Missing durable execution history",
        domain = JarvisSelfImprovementDomain.TASK_RECOVERY,
        evidence = "The current run state has no durable event history.",
        severity = JarvisImprovementSeverity.HIGH,
        expectedImpact = 5,
        estimatedEffort = 2,
        regressionRisk = 2
    )

    private fun steps() = listOf(
        JarvisImprovementStep("persist", "Persist run history", setOf("unit", "instrumentation"))
    )

    @Test
    fun coordinatorPersistsEveryStateTransitionAcrossFreshInstances() {
        val coordinator = JarvisSelfImprovementCoordinator(context)
        val approved = coordinator.start(mission(), finding(), steps())
        val implementing = coordinator.beginImplementation(approved)
        val checked = coordinator.recordStepChecks(
            implementing, "persist", setOf("unit", "instrumentation")
        )
        val validating = coordinator.beginValidation(checked)
        val ready = coordinator.recordValidation(
            validating, 10.0, 12.0, "Instrumentation and regression checks passed.", true
        )

        assertEquals(JarvisImprovementState.READY_FOR_REVIEW, ready.state)

        val recovered = JarvisSelfImprovementCoordinator(context)
            .historyForMission("coordinator-mission")
        assertEquals(
            listOf(
                JarvisImprovementState.APPROVED,
                JarvisImprovementState.IMPLEMENTING,
                JarvisImprovementState.IMPLEMENTING,
                JarvisImprovementState.VALIDATING,
                JarvisImprovementState.READY_FOR_REVIEW
            ),
            recovered.map { it.state }
        )
        assertTrue(recovered.all { it.findingId == "finding-1" })
    }

    @Test
    fun failedValidationIsPersistedAsIterationAndCanBeRetried() {
        val coordinator = JarvisSelfImprovementCoordinator(context)
        val approved = coordinator.start(mission(), finding(), steps())
        val implementing = coordinator.beginImplementation(approved)
        val checked = coordinator.recordStepChecks(
            implementing, "persist", setOf("unit", "instrumentation")
        )
        val validating = coordinator.beginValidation(checked)
        val iteration = coordinator.recordValidation(
            validating, 12.0, 8.0, "Regression check failed.", false
        )

        assertEquals(JarvisImprovementState.ITERATING, iteration.state)
        assertEquals(1, iteration.iteration)
        val events = JarvisSelfImprovementCoordinator(context)
            .historyForMission("coordinator-mission")
        assertEquals(JarvisImprovementState.ITERATING, events.last().state)
        assertEquals(1, events.last().iteration)
    }
}
