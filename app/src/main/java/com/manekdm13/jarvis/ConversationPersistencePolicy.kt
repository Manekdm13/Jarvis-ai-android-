package com.manekdm13.jarvis

/**
 * Keeps explicitly transient chat turns out of every durable conversation snapshot.
 *
 * A notification digest is visible in the current Compose session only. Because
 * later ordinary messages save a rolling transcript, filtering must be applied
 * at every persistence and prompt-context boundary, not only at the original turn.
 */
internal class ConversationPersistencePolicy {
    private val transientLines = linkedSetOf<String>()

    @Synchronized
    fun markTransient(lines: Collection<String>) {
        transientLines.addAll(lines)
    }

    @Synchronized
    fun persistable(messages: List<String>): List<String> {
        val currentLines = messages.toSet()
        transientLines.retainAll(currentLines)
        return messages.filterNot { it in transientLines }
    }
}
