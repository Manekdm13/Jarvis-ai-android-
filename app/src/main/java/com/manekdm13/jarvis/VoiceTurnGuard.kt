package com.manekdm13.jarvis

/**
 * Pure, deterministic guard for voice turns.
 *
 * Android's SpeechRecognizer can hear the device speaker while JARVIS is talking.
 * Comparison must preserve Unicode letters (including Urdu/Arabic script); an
 * ASCII-only filter turns Urdu into an empty string and defeats echo protection.
 */
internal class VoiceTurnGuard(
    private val duplicateWindowMs: Long = DEFAULT_DUPLICATE_WINDOW_MS
) {
    private var lastAcceptedTranscript: String = ""
    private var lastAcceptedAtMs: Long = Long.MIN_VALUE

    @Synchronized
    fun isLikelyAssistantEcho(
        transcript: String,
        assistantText: String,
        playbackActive: Boolean
    ): Boolean {
        if (!playbackActive) return false
        val heard = normalize(transcript)
        val spoken = normalize(assistantText)
        if (heard.length < MIN_ECHO_CHARS || spoken.isBlank()) return false
        if (spoken.contains(heard)) return true

        val heardWords = heard.split(' ').filter { it.length > 1 }.toSet()
        if (heardWords.size < MIN_ECHO_WORDS) return false
        val spokenWords = spoken.split(' ').filter { it.length > 1 }.toSet()
        val overlap = heardWords.count { it in spokenWords }.toDouble() / heardWords.size
        return overlap >= ECHO_WORD_OVERLAP
    }


    /**
     * Detects a genuine user interruption from partial recognition while JARVIS
     * is speaking. Assistant-echo prefixes are ignored; short explicit stop
     * commands remain interruptible in both English and Urdu.
     */
    @Synchronized
    fun isLikelyUserBargeIn(
        transcript: String,
        assistantText: String,
        playbackActive: Boolean
    ): Boolean {
        if (!playbackActive) return false
        val heard = normalize(transcript)
        val stopCommands = setOf("stop", "بس", "رکیں", "خاموش", "نہیں", "stop talking", "wait", "cancel", "pause", "hold on")
        val spoken = normalize(assistantText)
        if (heard in stopCommands) {
            // A short command can be an echo too: do not interrupt when JARVIS
            // is itself speaking that exact word or phrase.
            if (spoken == heard || spoken.contains(heard)) return false
            return true
        }
        if (heard.length < MIN_BARGE_IN_CHARS || heard.split(' ').count { it.length > 1 } < MIN_BARGE_IN_WORDS) return false
        if (isLikelyAssistantEcho(transcript, assistantText, playbackActive = true)) return false
        if (spoken.isNotBlank() && (spoken.startsWith(heard) || spoken.contains(heard))) return false
        return heard.length >= MIN_BARGE_IN_CHARS
    }

    /**
     * Suppresses immediate duplicate final-result callbacks without blocking a
     * legitimate repeated phrase after the short debounce window.
     */
    @Synchronized
    fun isDuplicateUserTurn(
        transcript: String,
        nowMs: Long = System.currentTimeMillis()
    ): Boolean {
        val normalized = normalize(transcript)
        if (normalized.isBlank()) return false
        val duplicate = normalized == lastAcceptedTranscript &&
            lastAcceptedAtMs != Long.MIN_VALUE &&
            nowMs >= lastAcceptedAtMs &&
            nowMs - lastAcceptedAtMs <= duplicateWindowMs
        if (!duplicate) {
            lastAcceptedTranscript = normalized
            lastAcceptedAtMs = nowMs
        }
        return duplicate
    }

    internal companion object {
        private const val MIN_BARGE_IN_CHARS = 7
        private const val MIN_BARGE_IN_WORDS = 2
        private const val MIN_ECHO_CHARS = 8
        private const val MIN_ECHO_WORDS = 3
        private const val ECHO_WORD_OVERLAP = 0.75
        private const val DEFAULT_DUPLICATE_WINDOW_MS = 1_800L

        /** Keeps all Unicode letters/digits, including Urdu script. */
        internal fun normalize(value: String): String = buildString(value.length) {
            value.forEach { character ->
                when {
                    character.isLetterOrDigit() -> append(character.lowercaseChar())
                    character.isWhitespace() -> append(' ')
                    else -> append(' ')
                }
            }
        }.trim().replace(Regex("\\s+"), " ")
    }
}
