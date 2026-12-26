package com.manekdm13.jarvis

import java.util.Locale

internal data class JarvisLaunchableApp(
    val label: String,
    val packageName: String,
    val activityName: String
)

internal sealed interface JarvisAppLaunchSelection {
    data class Exact(val app: JarvisLaunchableApp) : JarvisAppLaunchSelection
    data class Ambiguous(val labels: List<String>) : JarvisAppLaunchSelection
    data object NotFound : JarvisAppLaunchSelection
}

/**
 * Pure selection policy for opening apps the user has installed.
 * It never launches an app and never selects a fuzzy match automatically.
 */
internal object JarvisAppLaunchResolver {
    private fun normalize(value: String): String =
        value.trim().lowercase(Locale.ROOT).replace(Regex("\\s+"), " ")

    fun select(requestedName: String, installedApps: List<JarvisLaunchableApp>): JarvisAppLaunchSelection {
        if (requestedName.isBlank() || requestedName.length > 120) {
            return JarvisAppLaunchSelection.NotFound
        }
        val query = normalize(requestedName)
        val candidates = installedApps
            .filter { it.label.isNotBlank() && it.packageName.isNotBlank() && it.activityName.isNotBlank() }
            .distinctBy { "${it.packageName}/${it.activityName}" }

        // A package-name request is exact and can disambiguate duplicate launcher labels.
        val packageMatches = candidates.filter { normalize(it.packageName) == query }
        if (packageMatches.isNotEmpty()) {
            val byPackage = packageMatches.distinctBy { it.packageName }
            if (byPackage.size == 1) {
                return JarvisAppLaunchSelection.Exact(
                    byPackage.minBy { it.activityName }
                )
            }
        }

        val exactMatches = candidates.filter { normalize(it.label) == query }
        if (exactMatches.isNotEmpty()) {
            val byPackage = exactMatches.distinctBy { it.packageName }
            if (byPackage.size == 1) {
                // Let PackageManager choose the app's own default launcher activity at launch time.
                return JarvisAppLaunchSelection.Exact(byPackage.minBy { it.activityName })
            }
            return JarvisAppLaunchSelection.Ambiguous(
                byPackage.map { "${it.label} — ${it.packageName}" }.sorted().take(5)
            )
        }

        val suggestions = candidates
            .filter { normalize(it.label).startsWith(query) || normalize(it.label).contains(query) }
            .distinctBy { it.packageName }
            .map { "${it.label} — ${it.packageName}" }
            .sorted()
            .take(5)
        return if (suggestions.isEmpty()) JarvisAppLaunchSelection.NotFound
        else JarvisAppLaunchSelection.Ambiguous(suggestions)
    }
}
