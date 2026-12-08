package com.manekdm13.jarvis

/**
 * Consequential intents pause at a visible, one-time approval checkpoint.
 *
 * This title-level classifier is a conservative first gate. Tool adapters must
 * still enforce typed action policy and fresh approval at execution time.
 */
internal object JarvisTaskApprovalPolicy {
    private val explicitCommitmentIntent = Regex(
        """\b(send|submit|publish|post|delete|remove|purchase|buy|pay|transfer|withdraw|deposit|order|book|reserve|subscribe|sign|accept terms|grant|revoke|install|upload|share|export|call|modify|change password|change security|change permissions|enable accessibility|disable security)\b""",
        RegexOption.IGNORE_CASE
    )

    private val sensitiveIntent = Regex(
        """\b(message|email|whatsapp)\b""",
        RegexOption.IGNORE_CASE
    )

    private val draftPreparationIntent = Regex(
        """\b(draft|compose)\b""",
        RegexOption.IGNORE_CASE
    )

    fun requiresApproval(taskTitle: String): Boolean {
        // An explicit consequential verb always wins, including "draft and send".
        if (explicitCommitmentIntent.containsMatchIn(taskTitle)) return true
        // Preparing unsent content is reversible and should remain autonomous.
        if (draftPreparationIntent.containsMatchIn(taskTitle)) return false
        return sensitiveIntent.containsMatchIn(taskTitle)
    }
}
