package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class JarvisAgentActionAuthorizationTest {
    private class FakeApprovalLedger(
        private val grants: MutableSet<String> = mutableSetOf()
    ) : JarvisActionApprovalLedger {
        override fun consumeIfValid(
            missionId: String,
            taskId: String,
            actionFingerprint: String,
            nowMillis: Long
        ): Boolean = grants.remove("$missionId|$taskId|$actionFingerprint")
    }

    private fun mission(
        approved: Boolean = true,
        tools: Set<String> = setOf("browser.read", "files.create", "messaging.send"),
        expiresAt: Long = 10_000L
    ) = JarvisAgentMissionScope("mission-1", approved, tools, expiresAt)

    private fun action(
        kind: JarvisAgentActionKind,
        tool: String = "browser.read",
        fingerprint: String = "sha256:action-a",
        missionId: String = "mission-1",
        taskId: String = "task-1"
    ) = JarvisAgentAction(missionId, taskId, tool, kind, fingerprint)

    @Test
    fun approvedMissionAllowsReadOnlyAndLocalPreparationWithinToolScope() {
        val ledger = FakeApprovalLedger()
        listOf(
            JarvisAgentActionKind.PUBLIC_RESEARCH,
            JarvisAgentActionKind.READ_USER_SELECTED_FILE,
            JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
            JarvisAgentActionKind.CREATE_LOCAL_FILE
        ).forEach { kind ->
            val result = JarvisAgentActionAuthorization.authorize(
                mission(), action(kind), 100L, ledger
            )
            assertEquals(kind.name, JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION, result.decision)
        }
    }

    @Test
    fun consequentialActionRequiresFreshApprovalBoundToExactAction() {
        val ledger = FakeApprovalLedger(mutableSetOf("mission-1|task-1|sha256:action-a"))
        val result = JarvisAgentActionAuthorization.authorize(
            mission(), action(JarvisAgentActionKind.SEND_MESSAGE, "messaging.send"), 100L, ledger
        )
        assertEquals(JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION, result.decision)
        assertTrue(result.reason.contains("consumed"))
        val replay = JarvisAgentActionAuthorization.authorize(
            mission(), action(JarvisAgentActionKind.SEND_MESSAGE, "messaging.send"), 101L, ledger
        )
        assertEquals(JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL, replay.decision)
    }

    @Test
    fun approvalForDifferentPayloadCannotAuthorizeAction() {
        val ledger = FakeApprovalLedger(mutableSetOf("mission-1|task-1|sha256:other-action"))
        val result = JarvisAgentActionAuthorization.authorize(
            mission(), action(JarvisAgentActionKind.PUBLISH_CONTENT, "browser.read"), 100L, ledger
        )
        assertEquals(JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL, result.decision)
    }

    @Test
    fun missionAndToolScopeFailuresDenyEvenIfActionIsReadOnly() {
        val ledger = FakeApprovalLedger()
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(approved = false), action(JarvisAgentActionKind.PUBLIC_RESEARCH), 100L, ledger
            ).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(tools = setOf("files.create")),
                action(JarvisAgentActionKind.PUBLIC_RESEARCH),
                100L,
                ledger
            ).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(), action(JarvisAgentActionKind.PUBLIC_RESEARCH, missionId = "other"), 100L, ledger
            ).decision
        )
    }

    @Test
    fun expiredMissionAndUnknownOrMalformedActionsFailClosed() {
        val ledger = FakeApprovalLedger()
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(expiresAt = 100L), action(JarvisAgentActionKind.PUBLIC_RESEARCH), 100L, ledger
            ).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(), action(JarvisAgentActionKind.UNKNOWN), 50L, ledger
            ).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.DENY,
            JarvisAgentActionAuthorization.authorize(
                mission(), action(JarvisAgentActionKind.PUBLIC_RESEARCH, fingerprint = ""), 50L, ledger
            ).decision
        )
    }

    @Test
    fun allConsequentialKindsRequireApproval() {
        val ledger = FakeApprovalLedger()
        val consequential = JarvisAgentActionKind.entries - setOf(
            JarvisAgentActionKind.PUBLIC_RESEARCH,
            JarvisAgentActionKind.READ_USER_SELECTED_FILE,
            JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
            JarvisAgentActionKind.CREATE_LOCAL_FILE,
            JarvisAgentActionKind.UNKNOWN
        )
        consequential.forEach { kind ->
            val result = JarvisAgentActionAuthorization.authorize(
                mission(), action(kind), 100L, ledger
            )
            assertEquals(kind.name, JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL, result.decision)
        }
    }
}
