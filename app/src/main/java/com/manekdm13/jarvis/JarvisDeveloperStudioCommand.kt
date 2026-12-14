package com.manekdm13.jarvis

internal data class JarvisDeveloperStudioRequest(
    val projectName: String,
    val brief: String
)

/**
 * Recognizes explicit local website-creation instructions only.
 *
 * Questions, tutorials, and deployment/publishing requests are not dispatched.
 * The first Developer Studio version creates a local static site; it never deploys.
 */
internal object JarvisDeveloperStudioCommand {
    private val imperative = Regex(
        "^(?:hey\\s+)?(?:jarvis[, ]+)?(?:please\\s+)?(?:build|create|make|develop|design)\\b",
        RegexOption.IGNORE_CASE
    )
    private val websiteType = Regex(
        "\\b(website|web\\s+site|landing\\s+page|portfolio\\s+site)\\b",
        RegexOption.IGNORE_CASE
    )
    private val forbiddenExternalAction = Regex(
        "\\b(deploy|publish|go\\s+live|launch\\s+live|buy\\s+(?:a\\s+)?domain)\\b",
        RegexOption.IGNORE_CASE
    )
    private val forName = Regex("\\bfor\\s+(.+)$", RegexOption.IGNORE_CASE)

    fun parse(instruction: String): JarvisDeveloperStudioRequest? {
        val text = instruction.trim()
        if (text.isEmpty() || text.length > 4000 || text.endsWith("?")) return null
        if (!imperative.containsMatchIn(text) || !websiteType.containsMatchIn(text)) return null
        if (forbiddenExternalAction.containsMatchIn(text)) return null
        val lower = text.lowercase()
        if (lower.startsWith("how ") || lower.startsWith("can you ") ||
            lower.startsWith("could you ") || lower.startsWith("what ") ||
            lower.startsWith("where ") || lower.startsWith("why ")) return null

        val requestedName = forName.find(text)?.groupValues?.getOrNull(1)
            ?.trim()
            ?.trimEnd('.', '!', ',')
            ?.take(60)
        val projectName = requestedName?.takeIf { it.isNotBlank() }
            ?: if (Regex("portfolio\\s+site", RegexOption.IGNORE_CASE).containsMatchIn(text)) {
                "portfolio-website"
            } else if (Regex("landing\\s+page", RegexOption.IGNORE_CASE).containsMatchIn(text)) {
                "landing-page"
            } else {
                "website"
            }
        return JarvisDeveloperStudioRequest(projectName = projectName, brief = text)
    }
}
