package com.manekdm13.jarvis

import java.io.File
import kotlinx.coroutines.flow.Flow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.toList

/**
 * Boundary between JARVIS orchestration and a concrete native inference backend.
 * The llama.cpp Android binding will implement this interface; app/UI code must not
 * call JNI directly or retain model file handles.
 */
internal interface LocalInferenceEngine {
    val status: StateFlow<LocalModelStatus>

    suspend fun load(modelFile: File)

    /** Emits decoded tokens in order; collection cancellation must stop generation. */
    fun generate(prompt: String): Flow<String>

    suspend fun unload()
}

/** Adapts the streaming engine to the router's current complete-response contract. */
internal class RuntimeLocalAiProvider(
    private val engine: LocalInferenceEngine
) : LocalAiProvider {
    override val status: LocalModelStatus
        get() = engine.status.value

    override suspend fun generate(prompt: String): String {
        require(prompt.isNotBlank()) { "Prompt must not be blank." }
        check(status == LocalModelStatus.READY) {
            "Offline AI model is not ready (status: $status)."
        }
        val response = engine.generate(prompt).toList().joinToString(separator = "").trim()
        check(response.isNotEmpty()) { "Offline inference returned an empty response." }
        return response
    }
}
