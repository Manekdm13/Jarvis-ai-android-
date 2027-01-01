package com.manekdm13.jarvis

import java.util.Locale

/** Minimal, deterministic description of an app that exposes an Android launcher activity. */
internal data class JarvisLaunchableApp(
    val packageName: String,
    val label: String
)

/**
 * Resolve only an exact user-supplied app label (or exact package suffix).
 * Ambiguous labels are returned to the caller for clarification; no fuzzy launch.
 */
internal object JarvisInstalledAppMatcher {
    fun normalize(value: String): String = value
        .trim()
        .lowercase(Locale.ROOT)
        .replace(Regex("[^\\p{L}\\p{N}]+"), " ")
        .trim()
        .replace(Regex("\\s+"), " ")

    fun partialMatches(query: String, apps: List<JarvisLaunchableApp>): List<JarvisLaunchableApp> {
        if (query.length > 64) return emptyList()
        val requested = normalize(query)
        if (requested.length < 2) return emptyList()
        return apps.asSequence()
            .filter { normalize(it.label).contains(requested) || normalize(it.packageName).contains(requested) }
            .distinctBy { it.packageName }
            .sortedBy { normalize(it.label) }
            .toList()
    }

    fun exactMatches(requestedName: String, apps: List<JarvisLaunchableApp>): List<JarvisLaunchableApp> {
        if (requestedName.length > 128) return emptyList()
        val requested = normalize(requestedName)
        if (requested.isBlank()) return emptyList()
        return apps.asSequence()
            .filter { app ->
                normalize(app.label) == requested ||
                    normalize(app.packageName) == requested ||
                    normalize(app.packageName.substringAfterLast('.')) == requested
            }
            .distinctBy { it.packageName }
            .sortedBy { normalize(it.label) }
            .toList()
    }
}
