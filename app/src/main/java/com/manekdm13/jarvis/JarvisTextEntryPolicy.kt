package com.manekdm13.jarvis

/** Pure guard shared by phone text-entry actions and their regression tests. */
internal object JarvisTextEntryPolicy {
    const val MAX_TEXT_CHARS = 10_000

    fun mayType(
        text: String,
        userApproved: Boolean,
        isPasswordField: Boolean = false
    ): Boolean = userApproved && !isPasswordField && text.isNotBlank() && text.length <= MAX_TEXT_CHARS
}
