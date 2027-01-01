package com.manekdm13.jarvis

import android.content.SharedPreferences

/**
 * Typed preference access that diagnoses malformed or legacy values without
 * triggering SharedPreferences.getString()'s ClassCastException. Callers must
 * preserve the original value when this throws.
 */
internal fun SharedPreferences.readStringOrThrow(key: String): String? {
    val value = all[key] ?: return null
    return value as? String ?: throw IllegalStateException(
        "Stored preference '$key' has unexpected type ${value.javaClass.simpleName}; stored data was preserved."
    )
}

/** Typed counterpart for string-set preferences, validating every member. */
internal fun SharedPreferences.readStringSetOrThrow(key: String): Set<String>? {
    val value = all[key] ?: return null
    val entries = value as? Set<*> ?: throw IllegalStateException(
        "Stored preference '$key' has unexpected type ${value.javaClass.simpleName}; stored data was preserved."
    )
    return entries.map { entry ->
        entry as? String ?: throw IllegalStateException(
            "Stored preference '$key' contains a non-string entry; stored data was preserved."
        )
    }.toSet()
}
