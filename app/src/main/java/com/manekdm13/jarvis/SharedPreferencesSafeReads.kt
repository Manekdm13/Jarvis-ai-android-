package com.manekdm13.jarvis

import android.content.SharedPreferences

/**
 * Reads persisted values without SharedPreferences' unsafe casts.
 * Corrupt types are reported explicitly and the original value is never modified.
 */
internal fun SharedPreferences.readStringPreservingType(
    key: String,
    defaultValue: String?,
): String? {
    val value = all[key] ?: return defaultValue
    return value as? String ?: throw IllegalStateException(
        "Stored preference '$key' has an unexpected type. The original value was preserved."
    )
}

internal fun SharedPreferences.readStringSetPreservingType(
    key: String,
    defaultValue: Set<String> = emptySet(),
): Set<String> {
    val value = all[key] ?: return defaultValue
    val entries = value as? Set<*> ?: throw IllegalStateException(
        "Stored preference '$key' has an unexpected type. The original value was preserved."
    )
    if (entries.any { it !is String }) {
        throw IllegalStateException(
            "Stored preference '$key' contains non-text entries. The original value was preserved."
        )
    }
    return entries.filterIsInstance<String>().toSet()
}
