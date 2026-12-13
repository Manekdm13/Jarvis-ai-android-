package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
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
        tools: Set<String> = setOf("browser.read", "files.create", "messaging.send", "self_improvement.*"),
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
            assertEquals(
                kind.name,
                JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
                JarvisAgentActionAuthorization.authorize(mission(), action(kind), 100L, ledger).decision
            )
        }
    }

    @Test
    fun approvedSelfImprovementMissionCanInspectModifyAndTestItsOwnSystem() {
        val ledger = FakeApprovalLedger()
        val actions = listOf(
            action(JarvisAgentActionKind.INSPECT_JARVIS_SYSTEM, "self_improvement.repo.read"),
            action(JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM, "self_improvement.code.edit"),
            action(JarvisAgentActionKind.RUN_VALIDATION, "self_improvement.tests.run"),
            action(JarvisAgentActionKind.CREATE_DRAFT_BRANCH_OR_PR, "self_improvement.git.create")
        )
        actions.forEach { item ->
            assertEquals(
                item.toolId,
                JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
                JarvisAgentActionAuthorization.authorize(mission(), item, 100L, ledger).decision
            )
        }
    }

    @Test
    fun selfImprovementWildcardCannotAuthorizeToolsOutsideItsNamespace() {
        val result = JarvisAgentActionAuthorization.authorize(
            mission(tools = setOf("self_improvement.*")),
            action(JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM, "payments.transfer"),
            100L,
            FakeApprovalLedger()
        )
        assertEquals(JarvisActionAuthorizationDecision.DENY, result.decision)
    }

    @Test
    fun consequentialActionsStillRequireFreshApprovalAndRejectReplay() {
        val ledger = FakeApprovalLedger(mutableSetOf("mission-1|task-1|sha256:action-a"))
        val send = action(JarvisAgentActionKind.SEND_MESSAGE, "messaging.send")
        assertEquals(
            JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
            JarvisAgentActionAuthorization.authorize(mission(), send, 100L, ledger).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
            JarvisAgentActionAuthorization.authorize(mission(), send, 101L, ledger).decision
        )
        val deploy = action(JarvisAgentActionKind.DEPLOY_PRODUCTION, "self_improvement.deploy")
        assertEquals(
            JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
            JarvisAgentActionAuthorization.authorize(mission(), deploy, 101L, ledger).decision
        )
        val securityChange = action(
            JarvisAgentActionKind.MODIFY_AUTHORIZATION_OR_SECURITY_CONTROLS,
            "self_improvement.security.change"
        )
        assertEquals(
            JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
            JarvisAgentActionAuthorization.authorize(mission(), securityChange, 101L, ledger).decision
        )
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
                action(JarvisAgentActionKind.PUBLIC_RESEARCH), 100L, ledger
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
    fun allExternalConsequentialKindsRequireApproval() {
        val ledger = FakeApprovalLedger()
        val consequential = JarvisAgentActionKind.entries - setOf(
            JarvisAgentActionKind.PUBLIC_RESEARCH,
            JarvisAgentActionKind.READ_USER_SELECTED_FILE,
            JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
            JarvisAgentActionKind.CREATE_LOCAL_FILE,
            JarvisAgentActionKind.INSPECT_JARVIS_SYSTEM,
            JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM,
            JarvisAgentActionKind.RUN_VALIDATION,
            JarvisAgentActionKind.CREATE_DRAFT_BRANCH_OR_PR,
            JarvisAgentActionKind.UNKNOWN
        )
        consequential.forEach { kind ->
            assertEquals(
                kind.name,
                JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
                JarvisAgentActionAuthorization.authorize(mission(), action(kind), 100L, ledger).decision
            )
        }
    }

    @Test
    fun marketplaceApplyMessageContractAndWithdrawalRequireFreshExactApproval() {
        val ledger = FakeApprovalLedger(mutableSetOf("mission-1|task-1|sha256:apply-listing-123"))
        val apply = action(JarvisAgentActionKind.MARKETPLACE_APPLY, "marketplace.apply", "sha256:apply-listing-123")
        assertEquals(
            JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
            JarvisAgentActionAuthorization.authorize(mission(tools = setOf("marketplace.apply")), apply, 100L, ledger).decision
        )
        assertEquals(
            JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
            JarvisAgentActionAuthorization.authorize(mission(tools = setOf("marketplace.apply")), apply, 101L, ledger).decision
        )
        listOf(
            JarvisAgentActionKind.MARKETPLACE_MESSAGE,
            JarvisAgentActionKind.ACCEPT_CONTRACT,
            JarvisAgentActionKind.WITHDRAW_APPLICATION
        ).forEach { kind ->
            assertEquals(
                kind.name,
                JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
                JarvisAgentActionAuthorization.authorize(
                    mission(tools = setOf("marketplace." + kind.name.lowercase())),
                    action(kind, "marketplace.${kind.name.lowercase()}", "sha256:" + kind.name), 100L, ledger
                ).decision
            )
        }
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
                action(JarvisAgentActionKind.PUBLIC_RESEARCH), 100L, ledger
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
    fun allExternalConsequentialKindsRequireApproval() {
        val ledger = FakeApprovalLedger()
        val consequential = JarvisAgentActionKind.entries - setOf(
            JarvisAgentActionKind.PUBLIC_RESEARCH,
            JarvisAgentActionKind.READ_USER_SELECTED_FILE,
            JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
            JarvisAgentActionKind.CREATE_LOCAL_FILE,
            JarvisAgentActionKind.INSPECT_JARVIS_SYSTEM,
            JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM,
            JarvisAgentActionKind.RUN_VALIDATION,
            JarvisAgentActionKind.CREATE_DRAFT_BRANCH_OR_PR,
            JarvisAgentActionKind.UNKNOWN
        )
        consequential.forEach { kind ->
            assertEquals(
                kind.name,
                JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
                JarvisAgentActionAuthorization.authorize(mission(), action(kind), 100L, ledger).decision
            )
        }
    }
}