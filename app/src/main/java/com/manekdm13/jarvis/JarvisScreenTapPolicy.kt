package com.manekdm13.jarvis

/**
 * Fail-closed policy for taps that are explicitly reviewed by the phone owner.
 * This allows ordinary screen navigation while keeping consequential controls
 * on dedicated action-specific flows with their own approval.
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
        "search", "menu", "open menu", "more", "home", "back", "next", "previous",
        "next result", "settings", "preferences", "app settings", "account", "profile",
        "messages", "message", "chats", "chat", "calls", "contacts", "phone",
        "photos", "gallery", "camera", "videos", "albums", "files", "downloads",
        "documents", "music", "library", "bookmarks", "tabs", "recent", "apps",
        "notifications", "history", "help", "about", "accessibility", "display",
        "sound", "battery", "storage", "connection", "bluetooth", "wi-fi", "wifi",
        "network", "location", "language", "date and time", "privacy",
        "تلاش", "مینو", "مینو کھولیں", "اگلا نتیجہ", "واپس", "ہوم",
        "ترتیبات", "اکاؤنٹ", "پروفائل", "پیغامات", "چیٹس", "رابطے",
        "تصاویر", "گیلری", "فائلیں", "ڈاؤن لوڈز", "اطلاعات", "مدد"
    )

    /**
     * These labels can submit, alter, disclose, purchase, approve, delete or
     * otherwise change data. They are never exposed through generic clickText.
     */
    private val consequentialLabels = setOf(
        "send", "submit", "publish", "post", "delete", "remove", "clear", "reset",
        "pay", "payment", "transfer", "buy", "purchase", "order", "checkout",
        "call", "dial", "share", "forward", "approve", "accept", "allow", "deny",
        "grant", "revoke", "enable", "disable", "install", "uninstall", "save",
        "confirm", "continue", "yes", "done", "sign in", "sign up", "log in",
        "logout", "log out", "subscribe", "follow", "block", "report",
        "تصدیق", "اجازت دیں", "بھیجیں", "حذف کریں", "ادائیگی", "خریدیں"
    )

    private fun normalize(value: String): String =
        value.trim().lowercase().replace(Regex("\\s+"), " ")

    fun mayTap(label: String): Boolean {
        if (label.isBlank() || label.length > 100) return false
        val normalized = normalize(label)
        if (normalized in consequentialLabels) return false
        // Reject compound labels containing a high-impact action, e.g. "Send message".
        val tokens = normalized.split(Regex("[^\\p{L}\\p{N}]+")).filter { it.isNotBlank() }
        if (tokens.any { it in consequentialLabels }) return false
        return normalized in safeNavigationLabels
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
