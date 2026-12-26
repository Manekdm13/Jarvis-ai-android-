package com.manekdm13.jarvis

/**
 * RAM admission policy for Qwen3-1.7B INT8.
 *
 * The total-RAM floor uses Android's totalMem field (memory accessible by the
 * kernel), not the device's marketing "memory extension" / swap amount.
 */
internal class IncompleteLocalModelResponseException(message: String) : IllegalStateException(message)

internal object JarvisLocalModelPolicy {
    // Keep these plain constants JVM-testable without loading LiteRT's Channel class.
    const val QWEN3_THOUGHT_CHANNEL_NAME = "thought"
    const val QWEN3_THOUGHT_CHANNEL_START = "<think>"
    const val QWEN3_THOUGHT_CHANNEL_END = "</think>"

    enum class BackendChoice { GPU, CPU, REJECT }

    /**
     * A prior inference failure must not permanently disable a still-installed
     * model. Each new request may retry after memory pressure or transient native
     * runtime failures; active transitions remain non-retryable.
     */
    fun effectiveStatus(
        current: LocalModelStatus,
        modelInstalled: Boolean,
        modelIntegrityVerified: Boolean = false
    ): LocalModelStatus = when (current) {
        LocalModelStatus.DOWNLOADING, LocalModelStatus.LOADING, LocalModelStatus.BUSY -> current
        // A same-sized but corrupted file is not a recoverable inference failure.
        // Only a file which passed the pinned SHA-256 may be retried automatically.
        LocalModelStatus.FAILED ->
            if (modelInstalled && modelIntegrityVerified) LocalModelStatus.READY else LocalModelStatus.FAILED
        LocalModelStatus.READY ->
            if (modelInstalled && modelIntegrityVerified) LocalModelStatus.READY
            else if (modelInstalled) LocalModelStatus.FAILED
            else LocalModelStatus.NOT_DOWNLOADED
        else -> if (modelInstalled && modelIntegrityVerified) LocalModelStatus.READY
            else if (modelInstalled) LocalModelStatus.FAILED
            else LocalModelStatus.NOT_DOWNLOADED
    }

    /**
     * LiteRT-LM marks a context-window cutoff as "max_tokens". Never present
     * that partial stream as a complete answer. The API guarantees a terminal
     * message with a finish reason when a turn completes normally.
     */
    const val MAX_OUTPUT_TOKENS = 384

    /**
     * LiteRT-LM v0.21.0 uses "stop" for both natural EOS and maxOutputToken
     * exhaustion. The decode count disambiguates the latter conservatively:
     * reaching the full budget is treated as possibly truncated.
     */
    fun requireCompleteTurn(
        finishReason: String?,
        decodedTokenCount: Int,
        maxOutputTokens: Int = MAX_OUTPUT_TOKENS
    ) {
        if (finishReason.isNullOrBlank()) {
            throw IncompleteLocalModelResponseException(
                "The offline model stream ended without a completion marker. Please retry."
            )
        }
        if (finishReason == "max_tokens") {
            throw IncompleteLocalModelResponseException(
                "The offline model reached its context window and cut off the response. Please shorten the request and retry."
            )
        }
        require(maxOutputTokens > 0) { "Output-token budget must be positive." }
        if (decodedTokenCount !in 1 until maxOutputTokens) {
            throw IncompleteLocalModelResponseException(
                "The offline model used its entire output-token budget; the response may be truncated. Please shorten the request and retry."
            )
        }
    }

    const val MIN_DEVICE_TOTAL_RAM_BYTES = 6L * 1024L * 1024L * 1024L
    const val GPU_MIN_AVAILABLE_RAM_BYTES = 2L * 1024L * 1024L * 1024L
    const val CPU_MIN_AVAILABLE_RAM_BYTES = 4L * 1024L * 1024L * 1024L

    fun chooseBackend(
        totalRamBytes: Long,
        availableRamBytes: Long,
        lowMemory: Boolean,
        allowGpu: Boolean = true
    ): BackendChoice {
        if (lowMemory ||
            totalRamBytes < MIN_DEVICE_TOTAL_RAM_BYTES ||
            availableRamBytes < 0L
        ) {
            return BackendChoice.REJECT
        }
        if (allowGpu && availableRamBytes >= GPU_MIN_AVAILABLE_RAM_BYTES) {
            return BackendChoice.GPU
        }
        if (availableRamBytes >= CPU_MIN_AVAILABLE_RAM_BYTES) {
            return BackendChoice.CPU
        }
        return BackendChoice.REJECT
    }
}
