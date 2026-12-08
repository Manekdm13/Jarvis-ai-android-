package com.manekdm13.jarvis

import java.util.Locale

/**
 * Best-effort language policy for post-wake voice conversations.
 *
 * Recognition services may ignore automatic language-switch extras or lack Urdu
 * models. Transcript classification is therefore also used to choose the reply
 * language and local TTS voice; it is not presented as a substitute for ASR.
 */
internal object VoiceLanguagePolicy {
    const val URDU_TAG = "ur-PK"
    const val ENGLISH_TAG = "en-US"

    val supportedRecognitionTags = listOf(URDU_TAG, "en-PK", ENGLISH_TAG, "ur", "en")

    private val romanUrduWords = setOf(
        "aap", "ap", "aur", "acha", "achha", "agar", "aj", "aaj", "abhi",
        "batao", "btao", "batayein", "chahiye", "chahye", "ka", "ki", "ke",
        "kal", "kya", "kyun", "mein", "mujhe", "mjy", "mera", "meri", "mere",
        "nahi", "nai", "nahin", "kaise", "kab", "kahan", "kar", "kardo",
        "karen", "karo", "krdo", "krna", "hai", "hain", "tha", "thi",
        "tum", "tumhara", "shukriya", "madad", "mujhy", "bta",
        "mujhay"
    )

    // These first-person/request words are much less likely to appear in an
    // otherwise-English sentence than short tokens such as "ka", "hai" or "kal".
    private val strongRomanUrduMarkers = setOf(
        "aap", "ap", "batao", "btao", "batayein", "chahiye", "chahye",
        "mujhe", "mjy", "mujhy", "mujhay", "shukriya"
    )

    fun initialRecognitionTag(deviceLocale: Locale): String =
        if (deviceLocale.language.equals("ur", ignoreCase = true)) URDU_TAG else ENGLISH_TAG

    fun replyLanguageTag(transcript: String, fallbackTag: String = ENGLISH_TAG): String {
        if (containsUrduScript(transcript)) return URDU_TAG
        val tokens = transcript.lowercase(Locale.ROOT)
            .split(Regex("[^\\p{L}\\p{N}]+"))
            .filter(String::isNotBlank)
        val romanUrduCount = tokens.count { it in romanUrduWords }
        val hasStrongRomanUrduMarker = tokens.any { it in strongRomanUrduMarkers }
        return if (hasStrongRomanUrduMarker || romanUrduCount >= 2) {
            URDU_TAG
        } else {
            normalizeLanguageTag(fallbackTag)
        }
    }

    fun containsUrduScript(text: String): Boolean =
        text.any { it.code in 0x0600..0x06FF || it.code in 0x0750..0x077F }

    fun normalizeLanguageTag(tag: String?): String =
        if (tag?.substringBefore('-').equals("ur", ignoreCase = true)) URDU_TAG else ENGLISH_TAG
}
