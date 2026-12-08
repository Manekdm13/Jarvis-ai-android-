package com.manekdm13.jarvis

import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.media.AudioAttributes
import android.media.AudioFocusRequest
import android.media.AudioManager
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.speech.RecognitionListener
import android.speech.RecognizerIntent
import android.speech.SpeechRecognizer
import androidx.core.app.NotificationCompat
import java.util.Locale
import java.io.File

/**
 * User-started microphone session owner. Start only from a visible Activity after
 * RECORD_AUDIO is granted. The ongoing notification always exposes a Stop action.
 *
 * This service owns transient voice-call audio focus and recognition lifecycle.
 * Transcripts are delivered as package-scoped broadcasts so the UI can attach/detach
 * without owning the SpeechRecognizer lifecycle.
 */
class JarvisVoiceSessionService : Service() {
    private val handler = Handler(Looper.getMainLooper())
    private val audioManager by lazy { getSystemService(AudioManager::class.java) }
    private var audioFocusRequest: AudioFocusRequest? = null
    @Volatile private var audioFocusHeld = false
    private var recognizer: SpeechRecognizer? = null
    private var listening = false
    private var recognitionRestartRunnable: Runnable? = null
    private var wakeWordMode = false
    private var awaitingAssistantResponse = false
    private var pendingWakeBargeIn = false
    private var bargeInTimeout: Runnable? = null
    private var awaitingResponseTimeout: Runnable? = null
    private var wakeWordDetector: LocalWakeWordDetector? = null
    private val restartGate = VoiceRecognitionRestartGate()
    private val recognitionRetryPolicy = VoiceRecognitionRetryPolicy()
    private var languageTag: String = VoiceLanguagePolicy.initialRecognitionTag(Locale.getDefault())
    private var languageSwitchDisabled = false

    // The Activity can reattach after rotation/process recreation and ask for the
    // current session state without restarting microphone capture.
    private val stateQueryReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action != ACTION_QUERY_STATE) return
            val state = when {
                !restartGate.isActive -> "stopped"
                !audioFocusHeld -> "interrupted"
                awaitingAssistantResponse -> "awaiting_response"
                wakeWordMode && wakeWordDetector != null -> "waiting_for_wake_word"
                listening -> "listening"
                else -> "processing"
            }
            sendEvent(ACTION_STATE, state)
        }
    }

    override fun onCreate() {
        super.onCreate()
        val filter = android.content.IntentFilter(ACTION_QUERY_STATE)
        if (Build.VERSION.SDK_INT >= 33) {
            registerReceiver(stateQueryReceiver, filter, Context.RECEIVER_NOT_EXPORTED)
        } else {
            @Suppress("DEPRECATION")
            registerReceiver(stateQueryReceiver, filter)
        }
    }

    private val audioFocusListener = AudioManager.OnAudioFocusChangeListener { change ->
        handler.post {
            if (!restartGate.isActive) return@post
            when (change) {
                AudioManager.AUDIOFOCUS_GAIN -> {
                    audioFocusHeld = true
                    sendEvent(ACTION_STATE, "resuming")
                    if (wakeWordMode) {
                        if (!awaitingAssistantResponse && !listening && wakeWordDetector == null) {
                            startWakeWordDetection()
                        }
                    } else {
                        scheduleRecognitionRestart(180)
                    }
                }
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT,
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                    // Cancel a delayed restart while focus is unavailable. Otherwise its
                    // callback can consume the pending restart without restarting capture.
                    cancelRecognitionRestart()
                    audioFocusHeld = false
                    listening = false
                    runCatching { recognizer?.cancel() }
                    wakeWordDetector?.stop()
                    wakeWordDetector = null
                    sendEvent(ACTION_STATE, "interrupted")
                }
                AudioManager.AUDIOFOCUS_LOSS -> {
                    audioFocusHeld = false
                    publishError("The voice session was interrupted by another call or audio session.")
                    stopSession()
                }
            }
        }
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        when (intent?.action) {
            ACTION_STOP -> {
                stopSession()
                return START_NOT_STICKY
            }
            ACTION_RESUME_WAKE_WORD -> {
                if (wakeWordMode && restartGate.isActive && audioFocusHeld && awaitingAssistantResponse) {
                    cancelAwaitingResponseTimeout()
                    awaitingAssistantResponse = false
                    startWakeWordDetection()
                }
            }
            ACTION_BARGE_IN_READY -> {
                if (pendingWakeBargeIn && wakeWordMode && restartGate.isActive && audioFocusHeld) {
                    cancelBargeInTimeout()
                    pendingWakeBargeIn = false
                    startRecognition()
                }
            }
            ACTION_START, ACTION_START_WAKE_WORD -> {
                languageSwitchDisabled = false
                languageTag = intent.getStringExtra(EXTRA_LANGUAGE_TAG)
                    ?.takeIf { it.isNotBlank() } ?: VoiceLanguagePolicy.initialRecognitionTag(Locale.getDefault())
                wakeWordMode = intent.action == ACTION_START_WAKE_WORD
                awaitingAssistantResponse = false
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
                    publishError("Microphone permission is required.")
                    stopSelf()
                    return START_NOT_STICKY
                }
                createNotificationChannel()
                val notification = buildNotification()
                try {
                    if (Build.VERSION.SDK_INT >= 29) {
                        startForeground(NOTIFICATION_ID, notification, android.content.pm.ServiceInfo.FOREGROUND_SERVICE_TYPE_MICROPHONE)
                    } else {
                        startForeground(NOTIFICATION_ID, notification)
                    }
                } catch (error: SecurityException) {
                    publishError("Android blocked microphone service startup. Start the call from JARVIS while it is visible.")
                    stopSelf()
                    return START_NOT_STICKY
                }
                if (!acquireAudioFocus()) {
                    publishError("Android could not grant audio focus for the voice call.")
                    stopSession()
                    return START_NOT_STICKY
                }
                restartGate.activate()
                if (wakeWordMode) startWakeWordDetection() else startRecognition()
            }
            else -> return START_NOT_STICKY
        }
        return START_NOT_STICKY
    }

    private fun acquireAudioFocus(): Boolean {
        if (audioFocusHeld) return true
        val attributes = AudioAttributes.Builder()
            .setUsage(AudioAttributes.USAGE_VOICE_COMMUNICATION)
            .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
            .build()
        val request = AudioFocusRequest.Builder(AudioManager.AUDIOFOCUS_GAIN_TRANSIENT)
            .setAudioAttributes(attributes)
            .setOnAudioFocusChangeListener(audioFocusListener, handler)
            .setWillPauseWhenDucked(true)
            .build()
        audioFocusRequest = request
        val result = runCatching { audioManager.requestAudioFocus(request) }
            .getOrDefault(AudioManager.AUDIOFOCUS_REQUEST_FAILED)
        audioFocusHeld = result == AudioManager.AUDIOFOCUS_REQUEST_GRANTED
        return audioFocusHeld
    }

    private fun releaseAudioFocus() {
        audioFocusHeld = false
        audioFocusRequest?.let { request ->
            runCatching { audioManager.abandonAudioFocusRequest(request) }
        }
        audioFocusRequest = null
    }

    private fun startWakeWordDetection(allowDuringAssistantResponse: Boolean = false) {
        if (!wakeWordMode || !restartGate.isActive || !audioFocusHeld ||
            (awaitingAssistantResponse && !allowDuringAssistantResponse) || wakeWordDetector != null
        ) return
        // SpeechRecognizer must relinquish the input device before AudioRecord starts.
        recognizer?.destroy()
        recognizer = null
        listening = false
        val detector = LocalWakeWordDetector(
            context = applicationContext,
            modelDirectory = File(filesDir, "wakeword-model"),
            onWakePhrase = {
                wakeWordDetector = null
                if (wakeWordMode && restartGate.isActive && audioFocusHeld) {
                    // A wake phrase during assistant playback is a barge-in request.
                    // Clear the response wait before handing the microphone to SpeechRecognizer.
                    if (awaitingAssistantResponse) {
                        cancelAwaitingResponseTimeout()
                        awaitingAssistantResponse = false
                    }
                    pendingWakeBargeIn = true
                    sendEvent(ACTION_STATE, "wake_detected")
                    // Let the Activity stop cloud PCM/local TTS before SpeechRecognizer
                    // starts, preventing the assistant's final audio from leaking into ASR.
                    scheduleBargeInFallback()
                }
            },
            onFailure = { message ->
                wakeWordDetector = null
                publishError("Offline wake-word detector: $message")
                stopSession()
            }
        )
        wakeWordDetector = detector
        if (!detector.start()) {
            // start() reports a specific failure on the main thread.
            wakeWordDetector = null
        } else {
            sendEvent(ACTION_STATE, "waiting_for_wake_word")
        }
    }

    private fun startRecognition() {
        if (!restartGate.isActive || !audioFocusHeld || listening) return
        wakeWordDetector?.stop()
        wakeWordDetector = null
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            publishError("Speech recognition is unavailable on this device.")
            stopSession()
            return
        }
        if (recognizer == null) {
            recognizer = runCatching {
                // Use Android's configured recognition provider so its available Urdu
                // language packs and API 34+ language switching can be used. Offline
                // preference remains a request, not a guarantee.
                SpeechRecognizer.createSpeechRecognizer(this)
            }.getOrElse {
                publishError("Could not initialize speech recognition: " + (it.message ?: "unknown error"))
                stopSession()
                return
            }
            recognizer?.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
                    recognitionRetryPolicy.reset()
                    sendEvent(ACTION_STATE, "listening")
                }
                override fun onBeginningOfSpeech() {
                    sendEvent(ACTION_STATE, "hearing")
                }
                override fun onRmsChanged(rmsdB: Float) = Unit
                override fun onBufferReceived(buffer: ByteArray?) = Unit
                override fun onEndOfSpeech() {
                    // Android has closed this recognition utterance; wait for its final hypothesis.
                    sendEvent(ACTION_STATE, "processing")
                }
                override fun onEvent(eventType: Int, params: Bundle?) = Unit
                override fun onPartialResults(partialResults: Bundle?) {
                    if (!restartGate.isActive || !audioFocusHeld) return
                    val partial = partialResults
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()
                        ?.trim()
                        .orEmpty()
                    if (partial.isNotBlank()) sendEvent(ACTION_PARTIAL, partial.take(MAX_PARTIAL_CHARS))
                }

                override fun onResults(results: Bundle?) {
                    listening = false
                    if (!restartGate.isActive || !audioFocusHeld) return
                    val transcript = results
                        ?.getStringArrayList(SpeechRecognizer.RESULTS_RECOGNITION)
                        ?.firstOrNull()?.trim().orEmpty()
                    var transcriptQueued = false
                    sendEvent(ACTION_PARTIAL, "")
                    if (transcript.isNotBlank()) {
                        // Persist first so detached UI/process recreation cannot drop the utterance.
                        runCatching { VoiceEventInbox(applicationContext).enqueueTranscript(transcript) }
                            .onSuccess { event ->
                                if (event != null) {
                                    transcriptQueued = true
                                    sendTranscriptAvailable(event.id)
                                } else publishError("Voice transcript was not queued: inbox is full or unavailable.")
                            }
                            .onFailure { error ->
                                publishError("Voice transcript could not be saved safely: " + (error.message ?: "storage error"))
                            }
                    }
                    if (wakeWordMode) {
                        if (transcriptQueued) {
                            awaitingAssistantResponse = true
                            sendEvent(ACTION_STATE, "awaiting_response")
                            scheduleAwaitingResponseRecovery()
                            // Keep the local detector active during assistant playback.
                            // It owns AudioRecord; SpeechRecognizer starts only after a wake
                            // phrase has caused the detector to release the microphone.
                            startWakeWordDetection(allowDuringAssistantResponse = true)
                        } else {
                            startWakeWordDetection()
                        }
                    } else {
                        scheduleRecognitionRestart(250)
                    }
                }

                override fun onError(error: Int) {
                    listening = false
                    if (!restartGate.isActive) return
                    if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                        publishError("Microphone permission was revoked.")
                        stopSession()
                    } else if (Build.VERSION.SDK_INT >= 31 &&
                        (error == SpeechRecognizer.ERROR_LANGUAGE_NOT_SUPPORTED ||
                            error == SpeechRecognizer.ERROR_LANGUAGE_UNAVAILABLE) &&
                        !languageSwitchDisabled
                    ) {
                        // Some recognition providers do not have Urdu or mixed-language
                        // packs installed. Retry in English and tell the UI why language
                        // switching was disabled rather than looping on the same error.
                        languageSwitchDisabled = true
                        languageTag = VoiceLanguagePolicy.ENGLISH_TAG
                        sendEvent(ACTION_STATE, "language_fallback_english")
                        if (audioFocusHeld) scheduleRecognitionRestart(recognitionRetryPolicy.nextDelayMs())
                    } else if (audioFocusHeld) {
                        if (wakeWordMode) startWakeWordDetection()
                        else scheduleRecognitionRestart(recognitionRetryPolicy.nextDelayMs())
                    }
                }
            })
        }
        val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, languageTag)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            // API 34+ recognizers may detect and switch between Urdu and English
            // within an utterance. Providers may ignore these extras or require
            // their own language packs to be installed.
            if (Build.VERSION.SDK_INT >= 34 && !languageSwitchDisabled) {
                putExtra("android.speech.extra.ENABLE_LANGUAGE_SWITCH", "balanced")
                putStringArrayListExtra(
                    "android.speech.extra.LANGUAGE_SWITCH_ALLOWED_LANGUAGES",
                    ArrayList(VoiceLanguagePolicy.supportedRecognitionTags)
                )
                putStringArrayListExtra(
                    "android.speech.extra.LANGUAGE_DETECTION_ALLOWED_LANGUAGES",
                    ArrayList(VoiceLanguagePolicy.supportedRecognitionTags)
                )
            }
        }
        listening = true
        runCatching { recognizer?.startListening(request) }
            .onFailure {
                listening = false
                if (audioFocusHeld) {
                    if (wakeWordMode) startWakeWordDetection()
                    else scheduleRecognitionRestart(recognitionRetryPolicy.nextDelayMs())
                }
            }
    }

    private fun scheduleBargeInFallback() {
        cancelBargeInTimeout()
        val timeout = Runnable {
            bargeInTimeout = null
            if (pendingWakeBargeIn && wakeWordMode && restartGate.isActive && audioFocusHeld) {
                pendingWakeBargeIn = false
                startRecognition()
            }
        }
        bargeInTimeout = timeout
        handler.postDelayed(timeout, BARGE_IN_ACK_TIMEOUT_MS)
    }

    private fun cancelBargeInTimeout() {
        bargeInTimeout?.let(handler::removeCallbacks)
        bargeInTimeout = null
    }

    /**
     * A failed/empty assistant playback must not leave the wake-word session paused forever.
     * Normal playback completion resumes sooner through ACTION_RESUME_WAKE_WORD.
     */
    private fun scheduleAwaitingResponseRecovery() {
        cancelAwaitingResponseTimeout()
        val timeout = Runnable {
            awaitingResponseTimeout = null
            if (wakeWordMode && restartGate.isActive && audioFocusHeld && awaitingAssistantResponse) {
                awaitingAssistantResponse = false
                sendEvent(ACTION_STATE, "response_timeout_resuming_wake_word")
                startWakeWordDetection()
            }
        }
        awaitingResponseTimeout = timeout
        handler.postDelayed(timeout, AWAITING_RESPONSE_TIMEOUT_MS)
    }

    private fun cancelAwaitingResponseTimeout() {
        awaitingResponseTimeout?.let(handler::removeCallbacks)
        awaitingResponseTimeout = null
    }

    private fun cancelRecognitionRestart() {
        recognitionRestartRunnable?.let(handler::removeCallbacks)
        recognitionRestartRunnable = null
        restartGate.cancelRestart()
    }

    private fun scheduleRecognitionRestart(delayMs: Long) {
        if (!restartGate.requestRestart()) return
        lateinit var restart: Runnable
        restart = Runnable {
            // A cancelled callback must never consume a newer focus-restoration retry.
            if (recognitionRestartRunnable !== restart) return@Runnable
            recognitionRestartRunnable = null
            if (restartGate.consumeRestart() && !listening && audioFocusHeld) startRecognition()
        }
        recognitionRestartRunnable = restart
        handler.postDelayed(restart, delayMs)
    }

    private fun sendEvent(action: String, value: String) {
        sendBroadcast(Intent(action).setPackage(packageName).putExtra(EXTRA_VALUE, value))
    }

    private fun sendTranscriptAvailable(eventId: String) {
        sendBroadcast(Intent(ACTION_TRANSCRIPT).setPackage(packageName).putExtra(EXTRA_EVENT_ID, eventId))
    }

    private fun publishError(message: String) = sendEvent(ACTION_ERROR, message)

    private fun createNotificationChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "JARVIS voice call", NotificationManager.IMPORTANCE_LOW).apply {
                    description = "Visible status and stop control while JARVIS is using the microphone."
                    setShowBadge(false)
                }
            )
        }
    }

    private fun buildNotification(): Notification {
        val stopIntent = Intent(this, JarvisVoiceSessionService::class.java).setAction(ACTION_STOP)
        val stopPendingIntent = PendingIntent.getService(
            this, 701, stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val openIntent = packageManager.getLaunchIntentForPackage(packageName)
        val contentPendingIntent = openIntent?.let {
            PendingIntent.getActivity(this, 702, it, PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE)
        }
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("JARVIS voice call is active")
            .setContentText("Microphone listening is on. Tap Stop to end the call.")
            .setCategory(NotificationCompat.CATEGORY_SERVICE)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(contentPendingIntent)
            .addAction(android.R.drawable.ic_media_pause, "Stop call", stopPendingIntent)
            .build()
    }

    private fun stopSession() {
        restartGate.deactivate()
        handler.removeCallbacksAndMessages(null)
        recognitionRestartRunnable = null
        wakeWordMode = false
        awaitingAssistantResponse = false
        pendingWakeBargeIn = false
        cancelBargeInTimeout()
        cancelAwaitingResponseTimeout()
        wakeWordDetector?.stop()
        wakeWordDetector = null
        listening = false
        runCatching { recognizer?.cancel() }
        recognizer?.destroy()
        recognizer = null
        releaseAudioFocus()
        sendEvent(ACTION_STATE, "stopped")
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        restartGate.deactivate()
        handler.removeCallbacksAndMessages(null)
        recognitionRestartRunnable = null
        wakeWordDetector?.stop()
        wakeWordDetector = null
        runCatching { unregisterReceiver(stateQueryReceiver) }
        runCatching { recognizer?.cancel() }
        recognizer?.destroy()
        recognizer = null
        releaseAudioFocus()
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.manekdm13.jarvis.voice.START"
        const val ACTION_START_WAKE_WORD = "com.manekdm13.jarvis.voice.START_WAKE_WORD"
        const val ACTION_RESUME_WAKE_WORD = "com.manekdm13.jarvis.voice.RESUME_WAKE_WORD"
        const val ACTION_BARGE_IN_READY = "com.manekdm13.jarvis.voice.BARGE_IN_READY"
        const val ACTION_STOP = "com.manekdm13.jarvis.voice.STOP"
        const val ACTION_TRANSCRIPT = "com.manekdm13.jarvis.voice.TRANSCRIPT"
        const val ACTION_PARTIAL = "com.manekdm13.jarvis.voice.PARTIAL"
        const val ACTION_STATE = "com.manekdm13.jarvis.voice.STATE"
        const val ACTION_ERROR = "com.manekdm13.jarvis.voice.ERROR"
        const val ACTION_QUERY_STATE = "com.manekdm13.jarvis.voice.QUERY_STATE"
        const val EXTRA_LANGUAGE_TAG = "language_tag"
        const val EXTRA_VALUE = "value"
        const val EXTRA_EVENT_ID = "event_id"
        private const val CHANNEL_ID = "jarvis_voice_session"
        private const val NOTIFICATION_ID = 7301
        private const val MAX_PARTIAL_CHARS = 240
        private const val AWAITING_RESPONSE_TIMEOUT_MS = 120_000L
        private const val BARGE_IN_ACK_TIMEOUT_MS = 500L

        fun startIntent(context: android.content.Context, languageTag: String = VoiceLanguagePolicy.initialRecognitionTag(Locale.getDefault())): Intent =
            Intent(context, JarvisVoiceSessionService::class.java)
                .setAction(ACTION_START)
                .putExtra(EXTRA_LANGUAGE_TAG, languageTag)

        fun startWakeWordIntent(context: android.content.Context, languageTag: String = VoiceLanguagePolicy.initialRecognitionTag(Locale.getDefault())): Intent =
            Intent(context, JarvisVoiceSessionService::class.java)
                .setAction(ACTION_START_WAKE_WORD)
                .putExtra(EXTRA_LANGUAGE_TAG, languageTag)

        fun resumeWakeWordIntent(context: android.content.Context): Intent =
            Intent(context, JarvisVoiceSessionService::class.java).setAction(ACTION_RESUME_WAKE_WORD)

        fun bargeInReadyIntent(context: android.content.Context): Intent =
            Intent(context, JarvisVoiceSessionService::class.java).setAction(ACTION_BARGE_IN_READY)

        fun stopIntent(context: android.content.Context): Intent =
            Intent(context, JarvisVoiceSessionService::class.java).setAction(ACTION_STOP)
    }
}