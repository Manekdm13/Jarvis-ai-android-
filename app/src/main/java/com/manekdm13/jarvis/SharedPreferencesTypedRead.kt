package com.manekdm13.jarvis

import android.content.SharedPreferences

/** Reads a preference without SharedPreferences.getString()'s wrong-type crash. */
internal fun SharedPreferences.readStringOrThrow(key: String): String? {
    val value = all[key] ?: return null
    return value as? String ?: throw IllegalStateException(
        "Stored preference '$key' has unexpected type ${value.javaClass.simpleName}; original data was preserved."
    )
}
