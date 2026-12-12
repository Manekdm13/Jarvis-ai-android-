package com.manekdm13.jarvis

/**
 * Fail-closed policy for generic screen taps.
 *
 * Generic taps are restricted to a small set of navigation-only labels.
 * Any control outside this allowlist needs a dedicated action-specific flow
 * with its own confirmation and is never reachable through clickText().
 */
internal data class JarvisTapCandidate(
    val text: String,
    val contentDescription: String,
    val visible: Boolean,
    val enabled: Boolean,
    val clickable: Boolean
)

internal object JarvisScreenTapPolicy {
    private val safeNavigationLabels = setOf(
        "search",
        "open menu",
        "next result",
        "back",
        "home",
        "تلاش",
        "مینو کھولیں",
        "اگلا نتیجہ",
        "واپس",
        "ہوم"
    )

    private fun normalize(value: String): String =
        value.trim().lowercase().replace(Regex("\\s+"), " ")

    fun mayTap(label: String): Boolean {
        if (label.isBlank() || label.length > 100) return false
        return normalize(label) in safeNavigationLabels
    }

    /** Returns the sole exact, actionable candidate index; otherwise fails closed. */
    fun selectUniqueTarget(label: String, candidates: List<JarvisTapCandidate>): Int? {
        if (!mayTap(label)) return null
        val requested = normalize(label)
        val matches = candidates.indices.filter { index ->
            val candidate = candidates[index]
            candidate.visible &&
                candidate.enabled &&
                candidate.clickable &&
                (normalize(candidate.text) == requested ||
                    normalize(candidate.contentDescription) == requested)
        }
        return matches.singleOrNull()
    }
}
