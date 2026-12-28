package com.manekdm13.jarvis

import android.annotation.SuppressLint
import android.Manifest
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import androidx.core.content.ContextCompat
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
    private var recognizerUsesNetwork = false
    private var listening = false
    private val restartGate = VoiceRecognitionRestartGate()
    private var languageTag: String = Locale.getDefault().toLanguageTag()

    // The Activity can reattach after rotation/process recreation and ask for the
    // current session state without restarting microphone capture.
    private val stateQueryReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            when (intent?.action) {
                ACTION_AI_MODE_CHANGED -> {
                    handler.post { enforceCurrentRecognitionMode() }
                    return
                }
                ACTION_QUERY_STATE -> Unit
                else -> return
            }
            val state = when {
                !restartGate.isActive -> "stopped"
                !audioFocusHeld -> "interrupted"
                listening -> "listening"
                else -> "processing"
            }
            sendEvent(ACTION_STATE, state)
        }
    }

    override fun onCreate() {
        super.onCreate()
        val filter = android.content.IntentFilter(ACTION_QUERY_STATE).apply {
            addAction(ACTION_AI_MODE_CHANGED)
        }
        ContextCompat.registerReceiver(
            this,
            stateQueryReceiver,
            filter,
            ContextCompat.RECEIVER_NOT_EXPORTED
        )
    }

    private val audioFocusListener = AudioManager.OnAudioFocusChangeListener { change ->
        handler.post {
            if (!restartGate.isActive) return@post
            when (change) {
                AudioManager.AUDIOFOCUS_GAIN -> {
                    audioFocusHeld = true
                    sendEvent(ACTION_STATE, "resuming")
                    scheduleRecognitionRestart(180)
                }
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT,
                AudioManager.AUDIOFOCUS_LOSS_TRANSIENT_CAN_DUCK -> {
                    audioFocusHeld = false
                    listening = false
                    runCatching { recognizer?.cancel() }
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
            ACTION_START -> {
                languageTag = intent.getStringExtra(EXTRA_LANGUAGE_TAG)
                    ?.takeIf { it.isNotBlank() } ?: Locale.getDefault().toLanguageTag()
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
                startRecognition()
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

    @SuppressLint("NewApi") // On-device recognizer creation is gated by the SDK/policy checks below.
    private fun startRecognition() {
        if (!restartGate.isActive || !audioFocusHeld || listening) return

        val aiMode = JarvisAiModePreferences.current(applicationContext)
        val onDeviceAvailable = Build.VERSION.SDK_INT >= 31 &&
            SpeechRecognizer.isOnDeviceRecognitionAvailable(this)
        val recognitionPlan = JarvisVoiceRecognitionPolicy.plan(
            aiMode = aiMode,
            sdkInt = Build.VERSION.SDK_INT,
            onDeviceRecognizerAvailable = onDeviceAvailable
        )

        if (aiMode == AiMode.OFFLINE_ONLY && !recognitionPlan.useOnDeviceRecognizer) {
            publishError(
                "Offline-only voice recognition is unavailable on this Android version or device. " +
                    "No network recognizer was started. Use typed input or switch AI mode to Auto/Online."
            )
            stopSession()
            return
        }
        if (!SpeechRecognizer.isRecognitionAvailable(this)) {
            publishError("Speech recognition is unavailable on this device.")
            stopSession()
            return
        }
        if (recognizer == null) {
            recognizer = runCatching {
                when {
                    recognitionPlan.useOnDeviceRecognizer -> {
                        recognizerUsesNetwork = false
                        SpeechRecognizer.createOnDeviceSpeechRecognizer(this)
                    }
                    recognitionPlan.allowNetworkRecognizer -> {
                        recognizerUsesNetwork = true
                        SpeechRecognizer.createSpeechRecognizer(this)
                    }
                    else -> error("Offline-only speech policy forbids a network recognizer.")
                }
            }.getOrElse {
                publishError("Could not initialize speech recognition: " + (it.message ?: "unknown error"))
                stopSession()
                return
            }
            recognizer?.setRecognitionListener(object : RecognitionListener {
                override fun onReadyForSpeech(params: Bundle?) {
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
                    sendEvent(ACTION_PARTIAL, "")
                    if (transcript.isNotBlank()) {
                        // Persist first so detached UI/process recreation cannot drop the utterance.
                        runCatching { VoiceEventInbox(applicationContext).enqueueTranscript(transcript) }
                            .onSuccess { event ->
                                if (event != null) sendTranscriptAvailable(event.id)
                                else publishError("Voice transcript was not queued: inbox is full or unavailable.")
                            }
                            .onFailure { error ->
                                publishError("Voice transcript could not be saved safely: " + (error.message ?: "storage error"))
                            }
                    }
                    scheduleRecognitionRestart(250)
                }

                override fun onError(error: Int) {
                    listening = false
                    if (!restartGate.isActive) return
                    if (error == SpeechRecognizer.ERROR_INSUFFICIENT_PERMISSIONS) {
                        publishError("Microphone permission was revoked.")
                        stopSession()
                    } else if (!recognitionPlan.allowNetworkRecognizer &&
                        JarvisVoiceRecognitionPolicy.mustStopOfflineRecognizer(error)
                    ) {
                        publishError(
                            "The on-device speech recognizer cannot handle this language or has failed. " +
                                "Offline-only mode did not use a network recognizer. Use typed input or install a supported offline language pack."
                        )
                        stopSession()
                    } else if (audioFocusHeld) {
                        // No-match and speech-timeout errors remain recoverable. In
                        // Offline-only, the same on-device recognizer is restarted.
                        scheduleRecognitionRestart(650)
                    }
                }
            })
        }
        val request = Intent(RecognizerIntent.ACTION_RECOGNIZE_SPEECH).apply {
            putExtra(RecognizerIntent.EXTRA_LANGUAGE_MODEL, RecognizerIntent.LANGUAGE_MODEL_FREE_FORM)
            putExtra(RecognizerIntent.EXTRA_LANGUAGE, languageTag)
            putExtra(RecognizerIntent.EXTRA_PARTIAL_RESULTS, true)
            putExtra(RecognizerIntent.EXTRA_PREFER_OFFLINE, recognitionPlan.preferOffline)
        }
        listening = true
        runCatching { recognizer?.startListening(request) }
            .onFailure {
                listening = false
                if (recognitionPlan.allowNetworkRecognizer && audioFocusHeld) {
                    scheduleRecognitionRestart(900)
                } else {
                    publishError(
                        "The on-device speech recognizer could not start. Offline-only mode did not use a network recognizer."
                    )
                    stopSession()
                }
            }
    }

    /** Cancel an already-running system/network recognizer after Offline-only is committed. */
    private fun enforceCurrentRecognitionMode() {
        if (!restartGate.isActive) return
        val mode = JarvisAiModePreferences.current(applicationContext)
        if (!JarvisVoiceRecognitionPolicy.mustReplaceWithOfflineRecognizer(mode, recognizerUsesNetwork)) return
        listening = false
        runCatching { recognizer?.cancel() }
        runCatching { recognizer?.destroy() }
        recognizer = null
        recognizerUsesNetwork = false
        sendEvent(ACTION_STATE, "switching_to_offline")
        startRecognition()
    }

    private fun scheduleRecognitionRestart(delayMs: Long) {
        if (!restartGate.requestRestart()) return
        handler.postDelayed({
            if (restartGate.consumeRestart() && !listening && audioFocusHeld) startRecognition()
        }, delayMs)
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
        listening = false
        runCatching { recognizer?.cancel() }
        recognizer?.destroy()
        recognizer = null
        recognizerUsesNetwork = false
        releaseAudioFocus()
        sendEvent(ACTION_STATE, "stopped")
        stopForeground(STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    override fun onDestroy() {
        restartGate.deactivate()
        handler.removeCallbacksAndMessages(null)
        runCatching { unregisterReceiver(stateQueryReceiver) }
        runCatching { recognizer?.cancel() }
        recognizer?.destroy()
        recognizer = null
        recognizerUsesNetwork = false
        releaseAudioFocus()
        super.onDestroy()
    }

    companion object {
        const val ACTION_START = "com.manekdm13.jarvis.voice.START"
        const val ACTION_STOP = "com.manekdm13.jarvis.voice.STOP"
        const val ACTION_TRANSCRIPT = "com.manekdm13.jarvis.voice.TRANSCRIPT"
        const val ACTION_PARTIAL = "com.manekdm13.jarvis.voice.PARTIAL"
        const val ACTION_STATE = "com.manekdm13.jarvis.voice.STATE"
        const val ACTION_ERROR = "com.manekdm13.jarvis.voice.ERROR"
        const val ACTION_QUERY_STATE = "com.manekdm13.jarvis.voice.QUERY_STATE"
        const val ACTION_AI_MODE_CHANGED = "com.manekdm13.jarvis.voice.AI_MODE_CHANGED"
        const val EXTRA_LANGUAGE_TAG = "language_tag"
        const val EXTRA_VALUE = "value"
        const val EXTRA_EVENT_ID = "event_id"
        private const val CHANNEL_ID = "jarvis_voice_session"
        private const val NOTIFICATION_ID = 7301
        private const val MAX_PARTIAL_CHARS = 240

        fun startIntent(context: android.content.Context, languageTag: String = Locale.getDefault().toLanguageTag()): Intent =
            Intent(context, JarvisVoiceSessionService::class.java)
                .setAction(ACTION_START)
                .putExtra(EXTRA_LANGUAGE_TAG, languageTag)

        fun stopIntent(context: android.content.Context): Intent =
            Intent(context, JarvisVoiceSessionService::class.java).setAction(ACTION_STOP)
    }
}