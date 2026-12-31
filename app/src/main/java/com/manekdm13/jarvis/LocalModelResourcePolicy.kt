package com.manekdm13.jarvis

internal object LocalModelResourcePolicy {
    const val MIN_AVAILABLE_MEMORY_BYTES = 2_750_000_000L

    fun canInitialize(availableBytes: Long, lowMemory: Boolean): Boolean =
        !lowMemory && availableBytes >= MIN_AVAILABLE_MEMORY_BYTES
}
