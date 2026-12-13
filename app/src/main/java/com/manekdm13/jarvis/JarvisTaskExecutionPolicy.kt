package com.manekdm13.jarvis

/**
 * Prevents a language-model answer from being mistaken for successful execution.
 * Tasks that imply tool work need a successful Brain mission receipt; tasks that
 * imply consequential external effects stay blocked until a dedicated adapter exists.
 */
internal object JarvisTaskExecutionPolicy {
    private val toolWorkIntent = Regex(
        """\b(search|look up|find|browse|research|compare|calculate|compute|scholarship|freelance|upwork|fiverr|proposal|evaluate|discover|current prices|latest)\b""",
        RegexOption.IGNORE_CASE
    )

    private val consequentialIntent = Regex(
        """\b(install|download|create account|register|sign up|apply|submit|send|message|accept (?:the )?contract|withdraw|payout|payment|pay|transfer|upload|publish|purchase|buy|delete|book|reserve|call|change settings)\b""",
        RegexOption.IGNORE_CASE
    )

    fun requiresConsequentialAction(goal: String): Boolean =
        consequentialIntent.containsMatchIn(goal)

    fun isVerifiedCompletion(
        goal: String,
        strategy: String?,
        missionCompleted: Boolean?,
        missionTools: List<String>
    ): Boolean {
        if (requiresConsequentialAction(goal)) return false
        if (strategy == "brain-multi-tool-mission" && missionCompleted != true) return false
        if (toolWorkIntent.containsMatchIn(goal)) {
            return strategy == "brain-multi-tool-mission" &&
                missionCompleted == true &&
                missionTools.any { it != "capabilities.assess" }
        }
        return strategy != "brain-multi-tool-mission" || missionCompleted == true
    }

    fun blockedReason(
        goal: String,
        strategy: String?,
        missionCompleted: Boolean?,
        missionTools: List<String>,
        capabilityGaps: List<String>
    ): String {
        if (requiresConsequentialAction(goal)) {
            return "Execution blocked: this task requires a consequential external action. The current background worker can research and prepare drafts, but cannot perform that action."
        }
        if (missionCompleted == false) {
            return "Execution incomplete: JARVIS Brain reported that one or more registered tool steps failed. No completion was recorded."
        }
        val missing = capabilityGaps.distinct().take(5)
        if (missing.isNotEmpty()) {
            return "Execution blocked: required capability is not available yet (" + missing.joinToString() + "). A capability assessment is not execution."
        }
        if (toolWorkIntent.containsMatchIn(goal) &&
            (strategy != "brain-multi-tool-mission" || missionTools.none { it != "capabilities.assess" })
        ) {
            return "Execution blocked: no successful registered tool result was returned. A model-generated explanation is not proof that the requested work was done."
        }
        return "Execution blocked: JARVIS did not receive a verified completion result."
    }
}
