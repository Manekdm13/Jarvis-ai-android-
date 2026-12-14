package com.manekdm13.jarvis

/**
 * Typed authorization boundary for agent tool adapters.
 *
 * A user-approved self-improvement mission may authorize broad internal engineering
 * work. Consequential effects outside the code/test/PR sandbox still require a fresh,
 * exact-action approval immediately before execution.
 */
enum class JarvisAgentActionKind {
    PUBLIC_RESEARCH,
    READ_USER_SELECTED_FILE,
    CREATE_LOCAL_DRAFT,
    CREATE_LOCAL_FILE,
    DEVELOPER_PROJECT_CREATE,
    INSPECT_JARVIS_SYSTEM,
    MODIFY_JARVIS_SYSTEM,
    MODIFY_AUTHORIZATION_OR_SECURITY_CONTROLS,
    RUN_VALIDATION,
    CREATE_DRAFT_BRANCH_OR_PR,
    SEND_MESSAGE,
    SUBMIT_FORM,
    PUBLISH_CONTENT,
    DELETE_DATA,
    PURCHASE,
    MAKE_PAYMENT,
    TRANSFER_MONEY,
    WITHDRAW_MONEY,
    CREATE_ACCOUNT,
    ACCEPT_TERMS,
    MARKETPLACE_APPLY,
    MARKETPLACE_MESSAGE,
    ACCEPT_CONTRACT,
    WITHDRAW_APPLICATION,
    CHANGE_ACCOUNT_SECURITY,
    CHANGE_DEVICE_SETTINGS,
    GRANT_DEVICE_PERMISSION,
    INSTALL_APPLICATION,
    SHARE_PRIVATE_DATA,
    DEPLOY_PRODUCTION,
    UNKNOWN
}

enum class JarvisActionAuthorizationDecision {
    ALLOW_WITHIN_MISSION,
    REQUIRE_FRESH_APPROVAL,
    DENY
}

data class JarvisAgentMissionScope(
    val missionId: String,
    val approved: Boolean,
    val allowedToolIds: Set<String>,
    val expiresAtMillis: Long
)

data class JarvisAgentAction(
    val missionId: String,
    val taskId: String,
    val toolId: String,
    val kind: JarvisAgentActionKind,
    /** Stable digest of canonical action type + destination + material payload. Never a secret. */
    val actionFingerprint: String
)

data class JarvisActionApproval(
    val approvalId: String,
    val missionId: String,
    val taskId: String,
    val actionFingerprint: String,
    val approvedAtMillis: Long,
    val expiresAtMillis: Long
)

data class JarvisActionAuthorizationResult(
    val decision: JarvisActionAuthorizationDecision,
    val reason: String
)

/** Implementations must atomically consume a matching approval exactly once. */
fun interface JarvisActionApprovalLedger {
    fun consumeIfValid(
        missionId: String,
        taskId: String,
        actionFingerprint: String,
        nowMillis: Long
    ): Boolean
}

internal object JarvisAgentActionAuthorization {
    private val autonomousKinds = setOf(
        JarvisAgentActionKind.PUBLIC_RESEARCH,
        JarvisAgentActionKind.READ_USER_SELECTED_FILE,
        JarvisAgentActionKind.CREATE_LOCAL_DRAFT,
        JarvisAgentActionKind.CREATE_LOCAL_FILE,
        JarvisAgentActionKind.INSPECT_JARVIS_SYSTEM,
        JarvisAgentActionKind.MODIFY_JARVIS_SYSTEM,
        JarvisAgentActionKind.RUN_VALIDATION,
        JarvisAgentActionKind.CREATE_DRAFT_BRANCH_OR_PR
    )

    fun authorize(
        mission: JarvisAgentMissionScope,
        action: JarvisAgentAction,
        nowMillis: Long,
        approvals: JarvisActionApprovalLedger
    ): JarvisActionAuthorizationResult {
        if (!mission.approved) return deny("The mission has not been approved.")
        if (mission.missionId.isBlank() || action.missionId != mission.missionId) {
            return deny("The action is not bound to the approved mission.")
        }
        if (mission.expiresAtMillis <= nowMillis) return deny("The mission authorization has expired.")
        if (action.taskId.isBlank() || action.toolId.isBlank() || action.actionFingerprint.isBlank()) {
            return deny("The action is missing its task, tool, or fingerprint binding.")
        }
        if (!isToolAllowed(mission.allowedToolIds, action.toolId)) {
            return deny("This tool is outside the approved mission allowlist.")
        }
        if (action.kind == JarvisAgentActionKind.UNKNOWN) {
            return deny("Unknown action types fail closed.")
        }
        if (action.kind in autonomousKinds) {
            return JarvisActionAuthorizationResult(
                JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
                "Internal engineering action is within the approved mission."
            )
        }
        val consumed = approvals.consumeIfValid(
            missionId = action.missionId,
            taskId = action.taskId,
            actionFingerprint = action.actionFingerprint,
            nowMillis = nowMillis
        )
        return if (consumed) {
            JarvisActionAuthorizationResult(
                JarvisActionAuthorizationDecision.ALLOW_WITHIN_MISSION,
                "Fresh, action-bound approval was consumed for this execution."
            )
        } else {
            JarvisActionAuthorizationResult(
                JarvisActionAuthorizationDecision.REQUIRE_FRESH_APPROVAL,
                "A fresh approval for this exact action is required immediately before execution."
            )
        }
    }

    private fun isToolAllowed(allowedToolIds: Set<String>, toolId: String): Boolean {
        if (toolId in allowedToolIds) return true
        // This namespace wildcard is deliberately limited to JARVIS's own engineering sandbox.
        return "self_improvement.*" in allowedToolIds && toolId.startsWith("self_improvement.")
    }

    private fun deny(reason: String) = JarvisActionAuthorizationResult(
        JarvisActionAuthorizationDecision.DENY,
        reason
    )
}
