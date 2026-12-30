package com.manekdm13.jarvis

import android.annotation.SuppressLint
import android.speech.SpeechRecognizer

internal data class JarvisVoiceRecognitionPlan(
    val useOnDeviceRecognizer: Boolean,
    val allowNetworkRecognizer: Boolean,
    val preferOffline: Boolean
)

/**
 * Speech recognition policy is separate from model routing. Offline-only must
 * never instantiate the general system recognizer as a network fallback.
 */
internal object JarvisVoiceRecognitionPolicy {
    fun mustReplaceWithOfflineRecognizer(aiMode: AiMode, recognizerUsesNetwork: Boolean): Boolean =
        aiMode == AiMode.OFFLINE_ONLY && recognizerUsesNetwork

    @SuppressLint("InlinedApi") // Error codes are compile-time integer constants and safe to compare on API 26+.
    fun mustStopOfflineRecognizer(errorCode: Int): Boolean =
        errorCode in setOf(
            SpeechRecognizer.ERROR_NETWORK,
            SpeechRecognizer.ERROR_NETWORK_TIMEOUT,
            SpeechRecognizer.ERROR_SERVER,
            SpeechRecognizer.ERROR_SERVER_DISCONNECTED,
            SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE,
            SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED
        )

    fun plan(
        aiMode: AiMode,
        sdkInt: Int,
        onDeviceRecognizerAvailable: Boolean
    ): JarvisVoiceRecognitionPlan {
        val canUseOnDevice = sdkInt >= 31 && onDeviceRecognizerAvailable
        return when (aiMode) {
            AiMode.OFFLINE_ONLY -> JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = canUseOnDevice,
                allowNetworkRecognizer = false,
                preferOffline = true
            )
            AiMode.AUTO, AiMode.ONLINE_ONLY -> JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = canUseOnDevice,
                allowNetworkRecognizer = true,
                preferOffline = canUseOnDevice
            )
        }
    }
}
