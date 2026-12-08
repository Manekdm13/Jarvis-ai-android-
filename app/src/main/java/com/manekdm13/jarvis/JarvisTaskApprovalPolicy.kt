package com.manekdm13.jarvis

/**
 * Consequential intents pause at a visible, one-time approval checkpoint.
 *
 * Keep this policy conservative: tasks that can communicate externally, expose
 * user data, change account/device state, commit money, or alter/delete content
 * require a fresh approval before a worker can claim them.
 */
internal object JarvisTaskApprovalPolicy {
    private val sensitiveIntent = Regex(
        """\\b(send|submit|publish|post|delete|remove|purchase|buy|pay|transfer|withdraw|deposit|order|book|reserve|subscribe|sign|accept terms|grant|revoke|install|upload|share|export|call|message|email|whatsapp|modify|change password|change security|change permissions|enable accessibility|disable security)\\b""",
        RegexOption.IGNORE_CASE
    )

    fun requiresApproval(taskTitle: String): Boolean =
        sensitiveIntent.containsMatchIn(taskTitle)
}
