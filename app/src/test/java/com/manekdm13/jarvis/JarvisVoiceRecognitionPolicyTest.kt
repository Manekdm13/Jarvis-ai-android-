package com.manekdm13.jarvis

import org.junit.Assert.assertEquals
import org.junit.Test

class JarvisVoiceRecognitionPolicyTest {
    @Test
    fun offlineOnlyUsesOnDeviceRecognizerWhenAvailable() {
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = true,
                allowNetworkRecognizer = false,
                preferOffline = true
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.OFFLINE_ONLY, 35, true)
        )
    }

    @Test
    fun offlineOnlyRefusesNetworkFallbackWhenNoOnDeviceRecognizerExists() {
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = false,
                allowNetworkRecognizer = false,
                preferOffline = true
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.OFFLINE_ONLY, 35, false)
        )
    }

    @Test
    fun offlineOnlyCannotUseOnDeviceRecognizerBelowAndroid12() {
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = false,
                allowNetworkRecognizer = false,
                preferOffline = true
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.OFFLINE_ONLY, 30, true)
        )
    }

    @Test
    fun autoPrefersOnDeviceSpeechButMayUseSystemFallback() {
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = true,
                allowNetworkRecognizer = true,
                preferOffline = true
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.AUTO, 35, true)
        )
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = false,
                allowNetworkRecognizer = true,
                preferOffline = false
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.AUTO, 35, false)
        )
    }


    @Test
    fun switchingToOfflineOnlyReplacesAnAlreadyCreatedNetworkRecognizer() {
        assertEquals(
            true,
            JarvisVoiceRecognitionPolicy.mustReplaceWithOfflineRecognizer(
                AiMode.OFFLINE_ONLY,
                recognizerUsesNetwork = true
            )
        )
        assertEquals(
            false,
            JarvisVoiceRecognitionPolicy.mustReplaceWithOfflineRecognizer(
                AiMode.OFFLINE_ONLY,
                recognizerUsesNetwork = false
            )
        )
        assertEquals(
            false,
            JarvisVoiceRecognitionPolicy.mustReplaceWithOfflineRecognizer(
                AiMode.AUTO,
                recognizerUsesNetwork = true
            )
        )
    }

    @Test
    fun offlineOnlyStopsOnLanguageUnavailableAndNetworkErrors() {
        assertEquals(true, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE
        ))
        assertEquals(true, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED
        ))
        assertEquals(true, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_NETWORK
        ))
        assertEquals(true, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_NETWORK_TIMEOUT
        ))
    }

    @Test
    fun noMatchAndSpeechTimeoutRemainRecoverable() {
        assertEquals(false, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_NO_MATCH
        ))
        assertEquals(false, JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(
            android.speech.SpeechRecognizer.ERROR_SPEECH_TIMEOUT
        ))
    }

    @Test
    fun onlineOnlyMayUseGeneralRecognizerButNeverChangesAiModelRouting() {
        assertEquals(
            JarvisVoiceRecognitionPlan(
                useOnDeviceRecognizer = false,
                allowNetworkRecognizer = true,
                preferOffline = false
            ),
            JarvisVoiceRecognitionPolicy.plan(AiMode.ONLINE_ONLY, 30, false)
        )
    }
}
