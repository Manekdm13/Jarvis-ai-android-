package com.manekdm13.jarvis

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.content.Intent
import android.content.BroadcastReceiver
import android.content.IntentFilter
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.os.Build
import android.provider.AlarmClock
import android.provider.MediaStore
import android.provider.Settings
import android.speech.RecognizerIntent
import android.speech.tts.UtteranceProgressListener
import android.speech.tts.TextToSpeech
import android.widget.Toast
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.LifecycleOwner
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.rememberScrollState
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.ui.draw.scale
import androidx.compose.ui.layout.ContentScale
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.*
import androidx.compose.runtime.rememberCoroutineScope
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalClipboardManager
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.unit.dp
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

internal data class PendingPhoneAction(
    val title: String,
    val explanation: String,
    val requestedCommand: String,
    val intent: Intent
)

class MainActivity : ComponentActivity() {
    private var tts: TextToSpeech? = null
    private var cloudAudioTrack: android.media.AudioTrack? = null
    @Volatile private var voiceSessionActive = false
    @Volatile private var cloudPlaybackActive = false
    @Volatile private var localTtsPlaybackActive = false
    @Volatile private var currentSpokenText: String? = null
    private val voiceTurnGuard = VoiceTurnGuard()
    private val playbackGenerationGate = VoicePlaybackGenerationGate()
    private val aiModePreferences by lazy {
        getSharedPreferences("jarvis_settings", MODE_PRIVATE)
    }
    private val aiModeListener =
        android.content.SharedPreferences.OnSharedPreferenceChangeListener { preferences, key ->
            if (key == "ai_mode" &&
                !AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(preferences))
            ) {
                // Abort every registered HTTP request synchronously with the policy transition.
                AiNetworkConnections.registry.abortAll()
                // If cloud PCM is already playing, stop it and restart the same
                // utterance through a verified local Android TTS voice.
                val stopCloudPlayback = Runnable {
                    if (cloudPlaybackActive || localTtsPlaybackActive) {
                        // Android TTS voices can themselves require network access.
                        // Restart every active utterance through speak(), which
                        // reselects a verified on-device voice under Offline-only.
                        val text = currentSpokenText.orEmpty()
                        stopCurrentSpeech()
                        if (text.isNotBlank()) speak(text)
                    }
                }
                if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) {
                    stopCloudPlayback.run()
                } else {
                    mainHandler.post(stopCloudPlayback)
                }
            }
        }
    private var voiceTranscript: ((String) -> Unit)? = null
    private var voicePartialTranscript: ((String) -> Unit)? = null
    private var voiceStateConsumer: ((String) -> Unit)? = null
    private var taskConversationEventConsumer: ((TaskConversationEventStore.Event) -> Unit)? = null
    private val taskConversationEventStore by lazy { TaskConversationEventStore(applicationContext) }
    private val voiceEventInbox by lazy { VoiceEventInbox(applicationContext) }
    private val dispatchingVoiceEventIds = mutableSetOf<String>()
    private val mainHandler = Handler(Looper.getMainLooper())
    @Volatile private var remoteDispatchReconciliationRunning = false

    /** Drain persisted transcripts only while a conversation handler is attached. */
    private fun dispatchPendingVoiceEvents() {
        val handler = voiceTranscript ?: return
        val pending = runCatching { voiceEventInbox.pending() }.getOrElse { error ->
            android.util.Log.e("JARVIS", "Could not read durable voice inbox; pending data was preserved.", error)
            return
        }
        pending.forEach { event ->
            if (!dispatchingVoiceEventIds.add(event.id)) return@forEach
            try {
                val playbackActive = cloudPlaybackActive || localTtsPlaybackActive
                val likelySpeakerEcho = voiceTurnGuard.isLikelyAssistantEcho(
                    transcript = event.transcript,
                    assistantText = currentSpokenText.orEmpty(),
                    playbackActive = playbackActive
                )
                val duplicateTurn = voiceTurnGuard.isDuplicateUserTurn(event.transcript)
                if (!likelySpeakerEcho && !duplicateTurn) {
                    // Barge-in stops either cloud PCM playback or local Android TTS,
                    // but leaves the foreground microphone session alive.
                    if (playbackActive) stopCurrentSpeech()
                    handler.invoke(event.transcript)
                }
                // Acknowledge only after the attached conversation handler accepted it.
                voiceEventInbox.acknowledge(event.id)
            } catch (error: Exception) {
                android.util.Log.e("JARVIS", "Voice transcript dispatch failed; it remains queued.", error)
            } finally {
                dispatchingVoiceEventIds.remove(event.id)
            }
        }
    }

    private fun dispatchPendingTaskConversationEvents() {
        val consumer = taskConversationEventConsumer ?: return
        val pending = runCatching { taskConversationEventStore.pending() }.getOrElse { error ->
            android.util.Log.e("JARVIS", "Could not read task conversation outbox; events were preserved.", error)
            return
        }
        pending.forEach { event ->
            try {
                consumer.invoke(event)
                taskConversationEventStore.acknowledge(event.id)
            } catch (error: Exception) {
                android.util.Log.e("JARVIS", "Task update remains queued because conversation persistence failed.", error)
            }
        }
    }

    /** Recover queued Termux missions whenever the app returns to the foreground. */
    private fun reconcileRemoteDispatches() {
        if (!AiNetworkPolicy.isOnlineAiAllowed(
                AiNetworkPolicy.readMode(getSharedPreferences("jarvis_settings", MODE_PRIVATE))
            )) return
        val settings = getSharedPreferences("jarvis_settings", MODE_PRIVATE)
        val configuredGateway = try {
            settings.readStringOrThrow("ai_gateway_url")
        } catch (error: Exception) {
            android.util.Log.e("JARVIS", "Remote dispatch reconciliation blocked by a malformed gateway preference.", error)
            return
        }
        val gateway = configuredGateway
            ?.takeIf { it.startsWith("https://") }
            ?: "https://jarvis-ai-gateway.juttfaizan794.workers.dev"
        synchronized(this) {
            if (remoteDispatchReconciliationRunning) return
            remoteDispatchReconciliationRunning = true
        }
        Thread {
            try {
                val client = JarvisDevicePairingClient(applicationContext)
                val updates = client.reconcilePendingDispatches(gateway) +
                    client.reconcilePendingDedicatedHostDispatches(gateway)
                val outbox = TaskConversationEventStore(applicationContext)
                updates.forEach { update ->
                    val taskId = update.optString("task_id")
                    val title = update.optString("title").ifBlank { "JARVIS self-improvement" }
                    val events = update.optJSONArray("events") ?: org.json.JSONArray()
                    for (index in 0 until events.length()) {
                        val remote = events.optJSONObject(index) ?: continue
                        val type = remote.optString("type")
                        val kind = when (type) {
                            "task_started" -> TaskConversationEventStore.Kind.STARTED
                            "task_finished", "self_improvement_completed" -> TaskConversationEventStore.Kind.COMPLETED
                            "task_failed", "self_improvement_blocked" -> TaskConversationEventStore.Kind.FAILED
                            else -> TaskConversationEventStore.Kind.PROGRESS
                        }
                        if (type !in setOf("task_started", "task_finished", "task_failed",
                                "self_improvement_progress", "self_improvement_completed", "self_improvement_blocked")) continue
                        val details = remote.optJSONObject("details")?.toString().orEmpty()
                        val createdAt = remote.optString("created_at")
                        val message = when (type) {
                            "task_started" -> "The paired Termux agent has started this mission."
                            "task_finished", "self_improvement_completed" -> "The paired Termux agent completed the mission. Result: $details"
                            "self_improvement_progress" -> "JARVIS self-improvement progress: $details"
                            "self_improvement_blocked" -> "JARVIS self-improvement is blocked and needs review: $details"
                            else -> "The paired Termux agent reported a mission failure: $details"
                        }
                        val stableId = "$taskId|$type|$createdAt|$details"
                        outbox.appendOnce(stableId, taskId, title, kind, message)
                    }
                    val task = update.optJSONObject("task") ?: return@forEach
                    val status = task.optString("status")
                    if (status in setOf("completed", "failed")) {
                        val hasTerminalEvent = (0 until events.length()).any { index ->
                            events.optJSONObject(index)?.optString("type") in setOf("task_finished", "task_failed", "self_improvement_completed", "self_improvement_blocked")
                        }
                        if (!hasTerminalEvent) {
                            val result = task.optJSONObject("result")?.toString().orEmpty()
                            val kind = if (status == "completed") TaskConversationEventStore.Kind.COMPLETED
                                else TaskConversationEventStore.Kind.FAILED
                            val message = if (status == "completed") {
                                "The paired Termux mission completed. Result: $result"
                            } else {
                                "The paired Termux mission failed. Details: $result"
                            }
                            outbox.appendOnce("$taskId|terminal|$status|$result", taskId, title, kind, message)
                        }
                    }
                }
            } catch (error: Exception) {
                android.util.Log.w("JARVIS", "Remote dispatch reconciliation will retry on the next foreground session.", error)
            } finally {
                mainHandler.post {
                    remoteDispatchReconciliationRunning = false
                    dispatchPendingTaskConversationEvents()
                }
            }
        }.start()
    }

    override fun onResume() {
        super.onResume()
        reconcileRemoteDispatches()
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        AiGatewayClient.configure(applicationContext)
        aiModePreferences.registerOnSharedPreferenceChangeListener(aiModeListener)
        // Reconcile the encrypted task ledger with WorkManager after process restart.
        try {
            recoverInterruptedTasks(applicationContext, JarvisTaskEngine(applicationContext))
        } catch (error: Exception) {
            // Keep startup available, but never hide a recovery failure or overwrite unreadable data.
            android.util.Log.e("JARVIS", "Background task recovery was blocked; saved task data was preserved.", error)
        }
        tts = TextToSpeech(this) { status ->
            if (status == TextToSpeech.SUCCESS) {
                val engine = tts ?: return@TextToSpeech
                val preferences = getSharedPreferences("jarvis_settings", MODE_PRIVATE)
                val savedVoice = runCatching { preferences.readStringOrThrow("device_tts_voice") }.getOrNull()
                val availableVoices = engine.voices.orEmpty()
                val offlineOnly = !AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(preferences))
                val selected = if (offlineOnly) {
                    // Do not even select a network-backed voice while Offline-only
                    // is active. If no local English/Urdu voice exists, speak()
                    // will report that speech is unavailable instead of falling back.
                    val localVoices = availableVoices.filter { voice ->
                        OfflineTtsVoicePolicy.isAllowed(voice.isNetworkConnectionRequired, voice.locale?.language)
                    }
                    localVoices.firstOrNull { it.name == savedVoice }
                        ?: localVoices.filter { it.locale?.language == "en" }.maxByOrNull { it.quality }
                } else {
                    engine.language = Locale.US
                    val englishVoices = availableVoices.filter { it.locale?.language == "en" }
                    englishVoices.firstOrNull { it.name == savedVoice }
                        ?: englishVoices.maxByOrNull { voice ->
                            voice.quality * 100 + (if (voice.name.contains("neural", true) || voice.name.contains("enhanced", true)) 1000 else 0) -
                                (if (voice.isNetworkConnectionRequired) 100 else 0)
                        }
                }
                if (selected != null) engine.voice = selected
                engine.setOnUtteranceProgressListener(object : UtteranceProgressListener() {
                    override fun onStart(utteranceId: String?) {
                        if (!isCurrentPlaybackUtterance(utteranceId)) return
                        localTtsPlaybackActive = true
                        mainHandler.post { if (voiceSessionActive && !cloudPlaybackActive) beginVoiceListening() }
                    }
                    override fun onDone(utteranceId: String?) {
                        if (!isCurrentPlaybackUtterance(utteranceId)) return
                        localTtsPlaybackActive = false
                        mainHandler.post { if (voiceSessionActive) beginVoiceListening() }
                    }
                    override fun onError(utteranceId: String?) {
                        if (!isCurrentPlaybackUtterance(utteranceId)) return
                        localTtsPlaybackActive = false
                        mainHandler.post { if (voiceSessionActive) beginVoiceListening() }
                    }
                })
            }
        }
        setContent {
            JarvisApp(
                lifecycleOwner = this@MainActivity,
                onSpeak = { speak(it) },
                onSpeakLocalOnly = { speak(it, localOnly = true) },
                onStartVoice = { callback, onPartial -> startVoiceSession(callback, onPartial) },
                onStopVoice = { stopVoiceSession() },
                onVoiceStateConsumerChanged = { consumer -> voiceStateConsumer = consumer },
                onTaskEventConsumerChanged = { consumer ->
                    taskConversationEventConsumer = consumer
                    dispatchPendingTaskConversationEvents()
                }
            )
        }
    }

    private fun selectOfflineTtsVoice(text: String): Boolean {
        val engine = tts ?: return false
        val preferredLanguage = OfflineTtsVoicePolicy.preferredLanguage(text)
        val localVoices = engine.voices.orEmpty().filter { voice ->
            OfflineTtsVoicePolicy.isAllowed(voice.isNetworkConnectionRequired, voice.locale?.language) &&
                voice.locale?.language == preferredLanguage
        }
        val savedVoice = runCatching {
            getSharedPreferences("jarvis_settings", MODE_PRIVATE).readStringOrThrow("device_tts_voice")
        }.getOrNull()
        val selected = localVoices.firstOrNull { it.name == savedVoice }
            ?: localVoices.firstOrNull { it.name == engine.voice?.name }
            ?: localVoices.maxByOrNull { it.quality }
            ?: return false
        engine.voice = selected
        return engine.voice?.isNetworkConnectionRequired == false &&
            engine.voice?.locale?.language == preferredLanguage
    }

    private fun speak(message: String, localOnly: Boolean = false) {
        val text = message.trim().take(3200)
        if (text.isBlank()) return
        val settings = getSharedPreferences("jarvis_settings", MODE_PRIVATE)
        val onlineAiAllowed = AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))
        val mayUseCloudSpeech = SpeechPrivacyPolicy.mayUseCloudSpeech(localOnly, onlineAiAllowed)
        val forceLocalSpeech = !mayUseCloudSpeech
        if (forceLocalSpeech && !selectOfflineTtsVoice(text)) {
            Toast.makeText(this, if (localOnly) "Notification speech was kept local, but no on-device English or Urdu voice is installed." else "Offline-only mode is active, but no local English or Urdu speech voice is installed.", Toast.LENGTH_LONG).show()
            return
        }
        val playbackToken = playbackGenerationGate.begin()
        val utteranceId = "jarvis_reply_$playbackToken"
        currentSpokenText = text
        tts?.stop()
        cloudAudioTrack?.let { runCatching { it.pause(); it.flush(); it.stop(); it.release() } }
        cloudAudioTrack = null
        cloudPlaybackActive = false
        Thread {
            val gateway = try {
                settings.readStringOrThrow("ai_gateway_url")
                    ?.takeIf { it.startsWith("https://") }
                    ?: "https://jarvis-ai-gateway.juttfaizan794.workers.dev"
            } catch (error: Exception) {
                android.util.Log.e("JARVIS", "Cloud speech blocked by a malformed gateway preference.", error)
                null
            }
            // Recheck immediately before opening a network request. The registry
            // checks again at connection creation to close the remaining race.
            val cloudAudio = if (
                gateway == null || !mayUseCloudSpeech ||
                !AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))
            ) null else runCatching {
                AiGatewayClient.synthesizeSpeech(
                    gateway,
                    text,
                    runCatching { settings.readStringOrThrow("jarvis_voice") }.getOrNull()?.takeIf { it.isNotBlank() } ?: "Achird"
                )
            }.getOrNull()
            if (!playbackGenerationGate.isCurrent(playbackToken)) return@Thread
            if (cloudAudio != null && cloudAudio.first.isNotEmpty()) {
                val pcm = cloudAudio.first
                val sampleRate = cloudAudio.second.coerceIn(16000, 48000)
                val minBuffer = android.media.AudioTrack.getMinBufferSize(
                    sampleRate,
                    android.media.AudioFormat.CHANNEL_OUT_MONO,
                    android.media.AudioFormat.ENCODING_PCM_16BIT
                ).coerceAtLeast(4096)
                val track = runCatching {
                    android.media.AudioTrack.Builder()
                        .setAudioAttributes(
                            android.media.AudioAttributes.Builder()
                                .setUsage(android.media.AudioAttributes.USAGE_VOICE_COMMUNICATION)
                                .setContentType(android.media.AudioAttributes.CONTENT_TYPE_SPEECH)
                                .build()
                        )
                        .setAudioFormat(
                            android.media.AudioFormat.Builder()
                                .setEncoding(android.media.AudioFormat.ENCODING_PCM_16BIT)
                                .setSampleRate(sampleRate)
                                .setChannelMask(android.media.AudioFormat.CHANNEL_OUT_MONO)
                                .build()
                        )
                        .setBufferSizeInBytes(maxOf(minBuffer, minOf(pcm.size, sampleRate * 2)))
                        .setTransferMode(android.media.AudioTrack.MODE_STREAM)
                        .build()
                }.getOrNull()
                if (track != null) {
                    var modeAllowsCloudPlayback = false
                    val ownsPlayback = playbackGenerationGate.runIfCurrent(playbackToken) {
                        modeAllowsCloudPlayback =
                            AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))
                        if (modeAllowsCloudPlayback) {
                            cloudAudioTrack = track
                            cloudPlaybackActive = true
                        }
                    }
                    if (!ownsPlayback || !modeAllowsCloudPlayback) {
                        runCatching { track.release() }
                        if (playbackGenerationGate.isCurrent(playbackToken)) {
                            mainHandler.post {
                                if (playbackGenerationGate.isCurrent(playbackToken)) speak(text)
                            }
                        }
                        return@Thread
                    }
                    runCatching {
                        track.play()
                        mainHandler.post { if (voiceSessionActive) beginVoiceListening() }
                        var offset = 0
                        while (offset < pcm.size && cloudPlaybackActive) {
                            val written = track.write(pcm, offset, pcm.size - offset, android.media.AudioTrack.WRITE_BLOCKING)
                            if (written <= 0) break
                            offset += written
                        }
                    }
                    runCatching { track.pause(); track.flush(); track.stop(); track.release() }
                    if (cloudAudioTrack === track) cloudAudioTrack = null
                    if (playbackGenerationGate.isCurrent(playbackToken)) {
                        cloudPlaybackActive = false
                        mainHandler.post { if (voiceSessionActive) beginVoiceListening() }
                    }
                    return@Thread
                }
            }
            // Offline/failure fallback: use the highest-quality installed Android TTS voice.
            mainHandler.post {
                if (!playbackGenerationGate.isCurrent(playbackToken)) return@post
                cloudPlaybackActive = false
                val offlineNow = forceLocalSpeech || !AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))
                if (offlineNow && !selectOfflineTtsVoice(text)) {
                    localTtsPlaybackActive = false
                    Toast.makeText(
                        this@MainActivity,
                        "Offline-only mode is active, but no local English or Urdu speech voice is installed.",
                        Toast.LENGTH_LONG
                    ).show()
                    return@post
                }
                localTtsPlaybackActive = true
                val result = tts?.speak(text, TextToSpeech.QUEUE_FLUSH, null, utteranceId)
                if (result == TextToSpeech.ERROR && playbackGenerationGate.isCurrent(playbackToken)) {
                    localTtsPlaybackActive = false
                }
            }
        }.start()
    }

    private fun isCurrentPlaybackUtterance(utteranceId: String?): Boolean {
        val token = utteranceId?.substringAfterLast('_')?.toLongOrNull() ?: return false
        return playbackGenerationGate.isCurrent(token)
    }

    private fun stopCurrentSpeech() {
        playbackGenerationGate.invalidate()
        cloudPlaybackActive = false
        localTtsPlaybackActive = false
        cloudAudioTrack?.let { runCatching { it.pause(); it.flush(); it.stop(); it.release() } }
        cloudAudioTrack = null
        tts?.stop()
    }

    private fun startVoiceSession(callback: (String) -> Unit, onPartial: (String) -> Unit) {
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) { Toast.makeText(this, "Microphone permission is required.", Toast.LENGTH_LONG).show(); return }
        voiceTranscript = callback
        voicePartialTranscript = onPartial
        // Recover any utterances persisted while the UI or process was detached.
        dispatchPendingVoiceEvents()
        voiceSessionActive = true
        try { val intent = JarvisVoiceSessionService.startIntent(this); if (Build.VERSION.SDK_INT >= 26) startForegroundService(intent) else startService(intent) }
        catch (error: Exception) { voiceSessionActive = false; Toast.makeText(this, "Could not start voice call: " + (error.message ?: "Android blocked it"), Toast.LENGTH_LONG).show() }
    }
    private fun beginVoiceListening() { /* Microphone ownership belongs to JarvisVoiceSessionService. */ }
    private fun stopVoiceSession() { voiceSessionActive = false; voiceTranscript = null; voicePartialTranscript?.invoke(""); voicePartialTranscript = null; runCatching { startService(JarvisVoiceSessionService.stopIntent(this)) }; stopCurrentSpeech() }
    private val voiceEventReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            val value = intent?.getStringExtra(JarvisVoiceSessionService.EXTRA_VALUE).orEmpty()
            when (intent?.action) {
                JarvisVoiceSessionService.ACTION_TRANSCRIPT -> { voicePartialTranscript?.invoke(""); dispatchPendingVoiceEvents() }
                JarvisVoiceSessionService.ACTION_PARTIAL -> {
                    if (value.isNotBlank() && voiceTurnGuard.isLikelyUserBargeIn(
                            value, currentSpokenText.orEmpty(), cloudPlaybackActive || localTtsPlaybackActive
                        )) {
                        stopCurrentSpeech()
                    }
                    voicePartialTranscript?.invoke(value)
                }
                JarvisTaskWorker.ACTION_TASK_EVENT_AVAILABLE -> dispatchPendingTaskConversationEvents()
                JarvisVoiceSessionService.ACTION_ERROR -> {
                    // A fatal service startup/recognition error must also end the visible call state.
                    voiceSessionActive = false
                    voiceTranscript = null
                    voicePartialTranscript?.invoke("")
                    voicePartialTranscript = null
                    stopCurrentSpeech()
                    voiceStateConsumer?.invoke("error")
                    Toast.makeText(this@MainActivity, value, Toast.LENGTH_LONG).show()
                }
                JarvisVoiceSessionService.ACTION_STATE -> {
                    voiceStateConsumer?.invoke(value)
                    when (value) {
                    "interrupted" -> {
                        // The service lost audio focus to another call/session.
                        // Stop assistant output immediately; the service will resume
                        // recognition only after Android grants focus again.
                        stopCurrentSpeech()
                    }
                    "stopped" -> {
                        voiceSessionActive = false
                        stopCurrentSpeech()
                    }
                    }
                }
            }
        }
    }
    private var voiceReceiverRegistered = false
    override fun onStart() {
        super.onStart()
        if (!voiceReceiverRegistered) {
            val filter = IntentFilter().apply { addAction(JarvisVoiceSessionService.ACTION_TRANSCRIPT); addAction(JarvisVoiceSessionService.ACTION_PARTIAL); addAction(JarvisVoiceSessionService.ACTION_STATE); addAction(JarvisVoiceSessionService.ACTION_ERROR); addAction(JarvisTaskWorker.ACTION_TASK_EVENT_AVAILABLE) }
            if (Build.VERSION.SDK_INT >= 33) registerReceiver(voiceEventReceiver, filter, Context.RECEIVER_NOT_EXPORTED) else registerReceiver(voiceEventReceiver, filter)
            voiceReceiverRegistered = true
        }
        dispatchPendingVoiceEvents()
        // Reattach to an already-running foreground voice service without starting a new session.
        sendBroadcast(Intent(JarvisVoiceSessionService.ACTION_QUERY_STATE).setPackage(packageName))
    }
    override fun onStop() { if (voiceReceiverRegistered) { runCatching { unregisterReceiver(voiceEventReceiver) }; voiceReceiverRegistered = false }; super.onStop() }

    override fun onDestroy() {
        aiModePreferences.unregisterOnSharedPreferenceChangeListener(aiModeListener)
        stopCurrentSpeech()
        tts?.shutdown()
        tts = null
        super.onDestroy()
    }
}

@Composable
private fun JarvisApp(
    lifecycleOwner: LifecycleOwner,
    onSpeak: (String) -> Unit,
    onSpeakLocalOnly: (String) -> Unit,
    onStartVoice: ((String) -> Unit, (String) -> Unit) -> Unit,
    onStopVoice: () -> Unit,
    onVoiceStateConsumerChanged: (((String) -> Unit)?) -> Unit,
    onTaskEventConsumerChanged: (((TaskConversationEventStore.Event) -> Unit)?) -> Unit
) {
    val context = LocalContext.current
    val clipboardManager = LocalClipboardManager.current
    val memory = remember(context) { ConversationMemory(context.applicationContext) }
    val profileMemory = remember(context) { UserProfileMemory(context.applicationContext) }
    var userProfile by remember(profileMemory) { mutableStateOf(profileMemory.load()) }
    var activeUserProfile by remember(profileMemory) { mutableStateOf(profileMemory.loadSaved()) }
    var profileStatus by remember(profileMemory) { mutableStateOf(profileMemory.loadError.orEmpty()) }
    var input by remember { mutableStateOf("") }
    val settings = remember(context) {
        context.getSharedPreferences("jarvis_settings", Context.MODE_PRIVATE)
    }
    var gatewayUrl by remember {
        mutableStateOf(
            runCatching { settings.readStringOrThrow("ai_gateway_url") }.fold(
                onSuccess = { it?.takeIf(String::isNotBlank) ?: "https://jarvis-ai-gateway.juttfaizan794.workers.dev" },
                onFailure = { "" }
            )
        )
    }
    var gatewayTestStatus by remember { mutableStateOf("") }
    var aiModeName by remember(settings) {
        val saved = AiNetworkPolicy.readMode(settings)
        mutableStateOf(
            if (saved == null) "AUTO"
            else saved.takeIf { it in setOf("AUTO", "ONLINE_ONLY", "OFFLINE_ONLY") } ?: "OFFLINE_ONLY"
        )
    }
    var aiModeMenuExpanded by remember { mutableStateOf(false) }
    val localModelManager = remember(context) { LocalModelManager(context.applicationContext) }
    val localAiProvider = remember(context) { LiteRtLocalAiProvider(context.applicationContext, localModelManager) }
    var localModelVerified by remember { mutableStateOf(false) }
    var localModelDownloadActive by remember { mutableStateOf(false) }
    var localModelDownloadPercent by remember { mutableIntStateOf(0) }
    var localModelDownloadStatus by remember { mutableStateOf("") }
    LaunchedEffect(localModelManager) {
        localModelVerified = withContext(Dispatchers.IO) { localModelManager.verifyInstalledModel() }
    }
    val localAiCleanupScope = remember(localAiProvider) {
        CoroutineScope(SupervisorJob() + Dispatchers.IO)
    }
    DisposableEffect(localAiProvider) {
        onDispose {
            localAiCleanupScope.launch {
                try {
                    localAiProvider.shutdown()
                } finally {
                    localAiCleanupScope.cancel()
                }
            }
        }
    }
    var voiceChoice by remember {
        val savedVoiceResult = runCatching { settings.readStringOrThrow("jarvis_voice") }
        val savedVoice = savedVoiceResult.getOrNull()
        // Achird is the friendly natural default; preserve any other explicit user choice.
        // A malformed stored value is displayed with a safe in-memory fallback but is
        // never overwritten automatically, so recovery remains possible.
        val initialVoice = if (savedVoice == null || savedVoice == "Aoede") "Achird" else savedVoice
        if (savedVoiceResult.isSuccess && initialVoice != savedVoice) {
            settings.edit().putString("jarvis_voice", initialVoice).apply()
        }
        mutableStateOf(initialVoice)
    }
    var voiceMenuExpanded by remember { mutableStateOf(false) }
    var isThinking by remember { mutableStateOf(false) }
    var isCheckingUpdate by remember { mutableStateOf(false) }
    var updateStatus by remember { mutableStateOf("") }
    var showWebAgentDialog by remember { mutableStateOf(false) }
    var webAgentUrl by remember { mutableStateOf("https://") }
    var webAgentGoal by remember { mutableStateOf("") }
    var webAgentStatus by remember { mutableStateOf("") }
    var isRunningWebAgent by remember { mutableStateOf(false) }
    var showSettings by remember { mutableStateOf(false) }
    var showAccessibilityDisclosure by remember { mutableStateOf(false) }
    var accessibilityConsentAccepted by remember(settings) { mutableStateOf(runCatching { settings.getBoolean(JarvisAccessibilityService.CONSENT_PREFERENCE_KEY, false) }.getOrDefault(false)) }
    var showNotificationDisclosure by remember { mutableStateOf(false) }
    var notificationConsentAccepted by remember(context) {
        mutableStateOf(JarvisNotificationListener.hasDisclosureConsent(context))
    }
    var notificationSystemAccessEnabled by remember(context) {
        mutableStateOf(JarvisNotificationListener.isNotificationAccessEnabled(context))
    }
    DisposableEffect(lifecycleOwner, settings, context) {
        val refreshNotificationAccessState = {
            notificationConsentAccepted = JarvisNotificationListener.hasDisclosureConsent(context)
            notificationSystemAccessEnabled = JarvisNotificationListener.isNotificationAccessEnabled(context)
        }
        refreshNotificationAccessState()
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) refreshNotificationAccessState()
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }
    var selectedTab by remember { mutableStateOf("chat") }
    val sectionHubScrollState = rememberScrollState()
    LaunchedEffect(selectedTab) {
        if (selectedTab == "modules" || selectedTab == "section") {
            sectionHubScrollState.scrollTo(0)
        }
    }
    var activeSectionId by remember { mutableStateOf<String?>(null) }
    val taskEngine = remember(context) { JarvisTaskEngine(context.applicationContext) }
    var agentTasks by remember(taskEngine) { mutableStateOf(taskEngine.load()) }
    var taskLedgerError by remember(taskEngine) { mutableStateOf(taskEngine.loadError) }
    LaunchedEffect(selectedTab) {
        if (selectedTab == "agent") {
            // Reconcile persisted in-progress ledger tasks with WorkManager's durable queue.
            recoverInterruptedTasks(context, taskEngine)
            agentTasks = taskEngine.load()
            taskLedgerError = taskEngine.loadError
        }
    }
    var newTaskTitle by remember { mutableStateOf("") }
    var planGoal by remember { mutableStateOf("") }
    var isPlanning by remember { mutableStateOf(false) }
    var planStatus by remember { mutableStateOf("") }
    var pendingTaskApproval by remember { mutableStateOf<JarvisTask?>(null) }
    var showRemember by remember { mutableStateOf(false) }
    var rememberSearch by remember { mutableStateOf("") }
    var memoryEntries by remember(memory) { mutableStateOf(memory.load()) }
    val scope = rememberCoroutineScope()
    val researchTools = remember {
        JarvisSpecialistToolset(
            browserResearch = { gateway, target, goal ->
                AiGatewayClient.runWebAgent(gateway, target, goal)
            },
            localPythonRuntime = JarvisLocalPythonRuntime(context)
        )
    }
    DisposableEffect(researchTools) {
        onDispose { researchTools.close() }
    }
    var pendingAction by remember { mutableStateOf<PendingPhoneAction?>(null) }
    var pendingOwnerApproval by remember { mutableStateOf<Pair<String, org.json.JSONObject>?>(null) }
    var isExecutingOwnerApproval by remember { mutableStateOf(false) }
    var pendingTapTarget by remember { mutableStateOf<String?>(null) }
    var voiceSessionActive by remember { mutableStateOf(false) }
    var voiceTranscriptHandler by remember { mutableStateOf<(String) -> Unit>({}) }
    var voicePartialText by remember { mutableStateOf("") }
    var voiceSessionStatus by remember { mutableStateOf("Starting voice call…") }
    var galleryAccessGranted by remember { mutableStateOf(false) }
    var libraryStatus by remember { mutableStateOf("") }
    var messages by remember(memory) {
        val restored = memory.load()
        mutableStateOf(restored.ifEmpty {
            listOf("JARVIS: Online. Phone actions require your approval before they run.")
        })
    }
    var memoryError by remember(memory) { mutableStateOf(memory.loadError) }
    val conversationPersistencePolicy = remember { ConversationPersistencePolicy() }

    fun persistConversation(updated: List<String>): Boolean {
        val persistable = conversationPersistencePolicy.persistable(updated)
        val saved = memory.save(persistable)
        memoryError = memory.loadError
        memoryEntries = persistable
        return saved
    }

    fun record(question: String, reply: String) {
        // Voice turns persist their user message before AI work starts. Avoid writing
        // that same question a second time when the reply eventually arrives.
        val withQuestion = if (messages.lastOrNull() == "YOU: $question") messages
            else messages + "YOU: $question"
        val updated = (withQuestion + "JARVIS: $reply").takeLast(100)
        messages = updated
        persistConversation(updated)
        onSpeak(reply)
    }

    fun recordEphemeral(question: String, reply: String) {
        // Notification content may be displayed and spoken for this live session,
        // but must never enter encrypted conversation history or a later save.
        val userLine = "YOU: $question"
        val assistantLine = "JARVIS: $reply"
        val withQuestion = if (messages.lastOrNull() == userLine) messages else messages + userLine
        val updated = (withQuestion + assistantLine).takeLast(100)
        conversationPersistencePolicy.markTransient(listOf(userLine, assistantLine))
        messages = updated
        onSpeakLocalOnly(reply)
    }

    SideEffect {
        onVoiceStateConsumerChanged { state ->
            voiceSessionStatus = when (state) {
                "listening" -> "Listening"
                "hearing" -> "I’m listening…"
                "processing" -> "Processing what you said…"
                "resuming" -> "Reconnecting audio…"
                "interrupted" -> "Call audio interrupted — waiting to resume"
                "stopped" -> "Voice call ended"
                "error" -> "Voice call could not start. Check permissions and try again."
                else -> "Connecting…"
            }
            if (state == "stopped" || state == "error") voiceSessionActive = false
            else voiceSessionActive = true
        }
        onTaskEventConsumerChanged { event ->
        val line = "JARVIS [task ${event.taskId}]: ${event.taskTitle} — ${event.message}"
        if (line !in messages) {
            val updated = (messages + line).takeLast(100)
            if (!persistConversation(updated)) {
                memoryError = memory.loadError
                throw IllegalStateException(memory.loadError ?: "Could not save the task update.")
            }
            messages = updated
            }
            if (voiceSessionActive) onSpeak(event.message)
        }
    }


    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    LaunchedEffect(messages.size) {
        if (messages.isNotEmpty()) listState.animateScrollToItem(messages.lastIndex)
    }

    val voiceLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.StartActivityForResult()
    ) { result ->
        val spoken = result.data
            ?.getStringArrayListExtra(RecognizerIntent.EXTRA_RESULTS)
            ?.firstOrNull()
        if (!spoken.isNullOrBlank()) input = spoken
    }

    val microphonePermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            voiceSessionActive = true
            onStartVoice(voiceTranscriptHandler) { partial -> voicePartialText = partial }
        } else {
            record("voice call", "Microphone permission was not granted.")
        }
    }

    val galleryPermissionLauncher = rememberLauncherForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { grants ->
        galleryAccessGranted = grants.values.any { it }
        libraryStatus = if (galleryAccessGranted) "Gallery permission granted. Ask JARVIS to scan gallery." else "Gallery permission was not granted."
    }

    val folderPicker = rememberLauncherForActivityResult(
        ActivityResultContracts.OpenDocumentTree()
    ) { uri ->
        if (uri != null) {
            runCatching { JarvisPersonalLibrary.saveFolder(context, uri) }
                .onSuccess { libraryStatus = "Folder shared with JARVIS. You can now ask it to scan files." }
                .onFailure { libraryStatus = "Couldn't save folder access: ${it.message ?: "unknown error"}" }
        }
    }

    fun requestGalleryAccess() {
        val permissions = when {
            Build.VERSION.SDK_INT >= 34 -> arrayOf(
                Manifest.permission.READ_MEDIA_IMAGES,
                Manifest.permission.READ_MEDIA_VIDEO,
                Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED
            )
            Build.VERSION.SDK_INT >= 33 -> arrayOf(
                Manifest.permission.READ_MEDIA_IMAGES,
                Manifest.permission.READ_MEDIA_VIDEO
            )
            else -> arrayOf(Manifest.permission.READ_EXTERNAL_STORAGE)
        }
        galleryPermissionLauncher.launch(permissions)
    }

    fun sendMessage() {
        val question = input.trim()
        if (question.isEmpty()) return
        input = ""
        val normalizedCommand = question.lowercase(Locale.ROOT)
        when {
            normalizedCommand in setOf("show owner signing key", "export owner signing key") -> {
                scope.launch {
                    val result = withContext(Dispatchers.IO) {
                        runCatching { JarvisOwnerApprovalSigner().registration() }
                    }
                    record(question, result.fold(
                        onSuccess = { registration ->
                            "Owner public key registration (public key only; private key never leaves Android Keystore): " +
                                "owner_id=${registration.ownerId}; signing_key_id=${registration.signingKeyId}; " +
                                "fingerprint_sha256=${registration.fingerprintSha256}; " +
                                "hardware_backed=${registration.hardwareBacked}; jwk=${registration.publicKeyJwk}. " +
                                "The dedicated host administrator must pin these exact values before any owner-signed execution can be accepted. " +
                                "This does not provision or qualify a host."
                        },
                        onFailure = { error ->
                            "Owner signing key could not be prepared: ${error.message ?: "unknown error"}. No key registration was exported."
                        }
                    ))
                }
                return
            }
            normalizedCommand.startsWith("approve tool ") -> {
                val rawApproval = question.substringAfter("approve tool ").trim()
                val separator = rawApproval.indexOf(' ')
                if (separator <= 0) {
                    record(question, "Use: approve tool <registered.tool.name> <exact JSON input>. JARVIS will show the complete action before requesting biometrics.")
                } else {
                    val toolName = rawApproval.substring(0, separator).trim()
                    val inputJson = rawApproval.substring(separator + 1).trim()
                    val actionInput = runCatching { org.json.JSONObject(inputJson) }.getOrNull()
                    val canonicalInput = actionInput?.let { candidate ->
                        runCatching {
                            JarvisOwnerApprovalCanonicalizer.canonical(
                                JarvisOwnerApprovalCanonicalizer.toPlainObject(candidate)
                            )
                        }.getOrNull()
                    }
                    if (canonicalInput == null ||
                        canonicalInput.toByteArray(Charsets.UTF_8).size > 12_000) {
                        record(question, "The action input must be a bounded JSON object with safe integer values. Nothing was approved or sent.")
                    } else {
                        pendingOwnerApproval = toolName to actionInput!!
                        record(question, "Review the exact tool and input in the approval dialog. Nothing has been sent yet.")
                    }
                }
                return
            }
            normalizedCommand.startsWith("pair dedicated host ") -> {
                val parts = question.trim().split(Regex("\\s+"), limit = 5)
                if (parts.size != 5) {
                    record(question, "Use: pair dedicated host <host device ID> <one-time pairing code>. Generate the code on the separately provisioned host device. Pairing does not qualify or enable execution.")
                } else {
                    scope.launch {
                        val result = runCatching {
                            withContext(Dispatchers.IO) {
                                JarvisDevicePairingClient(context).pairDedicatedHost(gatewayUrl, parts[3], parts[4])
                            }
                        }
                        record(question, result.getOrElse { "Dedicated-host pairing failed: ${it.message ?: "unknown error"}. No host was paired." })
                    }
                }
                return
            }
            normalizedCommand.startsWith("pair device ") -> {
                val parts = question.trim().split(Regex("\\s+"), limit = 4)
                if (parts.size != 4) {
                    record(question, "Use: pair device <Termux device ID> <one-time pairing code>. Generate the code locally with the Termux agent's --pairing-code command.")
                } else {
                    scope.launch {
                        val result = runCatching {
                            withContext(Dispatchers.IO) {
                                JarvisDevicePairingClient(context).pair(gatewayUrl, parts[2], parts[3])
                            }
                        }
                        record(question, result.getOrElse { "Secure pairing failed: ${it.message ?: "unknown error"}. No device was paired." })
                    }
                }
                return
            }
            normalizedCommand in setOf("pause self improvement", "stop self improvement", "stop improving yourself", "jarvis stop improving") -> {
                scope.launch {
                    val result = runCatching {
                        withContext(Dispatchers.IO) {
                            val store = JarvisSelfImprovementMissionStore(context)
                            val activeCandidate = store.findLegacyTermuxMissionsToPause(System.currentTimeMillis())
                                .maxByOrNull { it.createdAtMillis }
                            check(store.loadError == null) {
                                store.loadError ?: "The encrypted mission ledger is unavailable."
                            }
                            val mission = requireNotNull(activeCandidate) {
                                "No unexpired mission previously dispatched to the legacy Termux worker is available to pause."
                            }
                            JarvisDevicePairingClient(context).dispatch(
                                gatewayUrl,
                                org.json.JSONObject()
                                    .put("operation", "pause_mission")
                                    .put("mission", org.json.JSONObject().put("id", mission.id))
                            )
                        }
                    }
                    record(question, result.fold(
                        { "Pause request queued for the latest approved mission. The paired Termux device must confirm it before I can report that execution has stopped." },
                        { "I couldn't queue a safe pause request: ${it.message ?: "unknown error"}. The agent may still be running; check its status before assuming it stopped." }
                    ))
                }
                return
            }
            normalizedCommand in setOf("host status", "dedicated host status") -> {
                scope.launch {
                    val result = runCatching {
                        withContext(Dispatchers.IO) {
                            JarvisDevicePairingClient(context).dedicatedHostReadiness(gatewayUrl)
                        }
                    }
                    record(question, result.fold(
                        { response ->
                            val host = response.optJSONObject("host")
                            val deviceId = host?.optString("deviceId")?.takeIf { it.isNotBlank() }
                                ?: "not configured"
                            val eligible = host?.optBoolean("dispatchEligible", false) == true
                            val adminFlag = host?.optBoolean("adminQualificationFlag", false) == true
                            val enrolled = host?.optBoolean("enrollmentPresent", false) == true
                            val paired = host?.optBoolean("pairedKeyPresent", false) == true
                            val heartbeat = host?.optBoolean("heartbeatFresh", false) == true
                            "Dedicated host $deviceId: " +
                                (if (eligible) "readiness checks passed." else "not ready for dispatch.") +
                                "\nAdministrator qualification flag: $adminFlag." +
                                "\nActive enrollment: $enrolled; paired signing key: $paired; fresh broker heartbeat: $heartbeat." +
                                "\n" + response.optString("reason", "No readiness reason was provided.") +
                                "\nNo source execution is authorized by this status check."
                        },
                        { "Dedicated-host readiness check failed: ${it.message ?: "unknown gateway error"}." }
                    ))
                }
                return
            }
            normalizedCommand.startsWith("mission status ") -> {
                val missionId = normalizedCommand.substringAfter("mission status ").trim()
                scope.launch {
                    val result = runCatching {
                        withContext(Dispatchers.IO) {
                            AiGatewayClient.configure(context)
                            AiGatewayClient.getCanonicalMissionStatus(gatewayUrl, missionId)
                        }
                    }
                    record(question, result.fold(
                        { response ->
                            val mission = response.optJSONObject("mission")
                            val state = mission?.optString("state")?.takeIf { it.isNotBlank() } ?: "unknown"
                            val tasks = mission?.optJSONArray("tasks")
                            val taskSummary = tasks?.let { array ->
                                (0 until array.length()).mapNotNull { index ->
                                    array.optJSONObject(index)?.let { task ->
                                        "${task.optString("task_id")}: ${task.optString("state")} (${task.optString("specialist_id")})"
                                    }
                                }.joinToString("\n")
                            }.orEmpty()
                            "Canonical mission $missionId is $state. Execution enabled: ${response.optBoolean("executionEnabled", false)}." +
                                if (taskSummary.isNotBlank()) "\n$taskSummary" else ""
                        },
                        { "Canonical mission status is unavailable: ${it.message ?: "unknown gateway error"}." }
                    ))
                }
                return
            }
            JarvisSelfImprovementCommand.isDirectApproval(question) -> {
                scope.launch {
                    val result = runCatching {
                        withContext(Dispatchers.IO) {
                            val mission = JarvisSelfImprovementCommand.createApprovedMission(question)
                            val store = JarvisSelfImprovementMissionStore(context)
                            store.save(mission)
                            check(mission.executionState == JarvisSelfImprovementExecutionState.WAITING_FOR_DEDICATED_HOST) {
                                "A new self-improvement mission must remain waiting until the dedicated host is independently qualified."
                            }
                            AiGatewayClient.configure(context)
                            val canonical = AiGatewayClient.createCanonicalMission(gatewayUrl, mission)
                            mission to canonical
                        }
                    }
                    record(question, result.fold(
                        { (mission, canonical) ->
                            "Your approved mission is saved locally and in the canonical Cloudflare D1 ledger. Status: ${canonical.optString("state", "created")}; execution enabled: ${canonical.optBoolean("executionEnabled", false)}. Mission ID: ${mission.id}. The workflow remains approval-gated; no source execution was dispatched. A fresh hardware-backed owner approval and independent dedicated-host qualification are still required for each attempt."
                        },
                        { error ->
                            "The mission could not be fully synchronized. Local approval may be saved, but the canonical D1/Workflow record was not confirmed: ${error.message ?: "unknown error"}. No source execution was dispatched."
                        }
                    ))
                }
                return
            }
            normalizedCommand in setOf("scan gallery", "search gallery", "index gallery") -> {
                val granted = if (Build.VERSION.SDK_INT >= 34) {
                    context.checkSelfPermission(Manifest.permission.READ_MEDIA_IMAGES) == PackageManager.PERMISSION_GRANTED ||
                        context.checkSelfPermission(Manifest.permission.READ_MEDIA_VIDEO) == PackageManager.PERMISSION_GRANTED ||
                        context.checkSelfPermission(Manifest.permission.READ_MEDIA_VISUAL_USER_SELECTED) == PackageManager.PERMISSION_GRANTED
                } else if (Build.VERSION.SDK_INT >= 33) {
                    context.checkSelfPermission(Manifest.permission.READ_MEDIA_IMAGES) == PackageManager.PERMISSION_GRANTED ||
                        context.checkSelfPermission(Manifest.permission.READ_MEDIA_VIDEO) == PackageManager.PERMISSION_GRANTED
                } else {
                    context.checkSelfPermission(Manifest.permission.READ_EXTERNAL_STORAGE) == PackageManager.PERMISSION_GRANTED
                }
                if (granted) record(question, JarvisPersonalLibrary.scanGallery(context))
                else {
                    requestGalleryAccess()
                    record(question, "Android needs your permission to index gallery images and videos. Review the permission prompt; you can grant selected media only.")
                }
                return
            }
            normalizedCommand in setOf("scan files", "index files", "search files") -> {
                record(question, JarvisPersonalLibrary.scanSavedFolder(context))
                return
            }
            normalizedCommand.startsWith("read file ") -> {
                record(question, JarvisPersonalLibrary.readTextFile(context, question.substringAfter("read file ").trim()))
                return
            }
            normalizedCommand.startsWith("open file ") -> {
                record(question, JarvisPersonalLibrary.openFile(context, question.substringAfter("open file ").trim()))
                return
            }
            normalizedCommand in setOf("read screen", "what is on my screen", "what's on my screen", "inspect screen") -> {
                record(question, JarvisAccessibilityService.readScreen(JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT))
                return
            }
            normalizedCommand in setOf("check notifications", "read notifications", "show notifications", "summarize notifications") -> {
                recordEphemeral(question, JarvisNotificationListener.digest(context))
                return
            }
            normalizedCommand == "scroll down" -> {
                record(question, if (JarvisAccessibilityService.scroll(true, JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT)) "Scrolled the current screen down." else "I couldn't scroll. Enable JARVIS Accessibility and open a scrollable screen.")
                return
            }
            normalizedCommand == "scroll up" -> {
                record(question, if (JarvisAccessibilityService.scroll(false, JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT)) "Scrolled the current screen up." else "I couldn't scroll. Enable JARVIS Accessibility and open a scrollable screen.")
                return
            }
            normalizedCommand in setOf("go back", "press back") -> {
                record(question, if (JarvisAccessibilityService.globalBack(JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT)) "Went back." else "Accessibility access is not enabled.")
                return
            }
            normalizedCommand in setOf("go home", "press home") -> {
                record(question, if (JarvisAccessibilityService.globalHome(JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT)) "Returned to the home screen." else "Accessibility access is not enabled.")
                return
            }
            normalizedCommand.startsWith("calculate ") || normalizedCommand.startsWith("calc ") -> {
                val expression = question.substringAfter(' ').trim()
                if (expression.isBlank()) {
                    record(question, "Tell me the arithmetic expression after 'calculate'.")
                } else {
                    scope.launch {
                        val result = runCatching {
                            withContext(Dispatchers.IO) { researchTools.calculate(expression) }
                        }.getOrElse { error ->
                            JarvisToolResult(ok = false, error = error.message ?: "Local calculation failed.")
                        }
                        record(question, if (result.ok) {
                            "Result: ${result.output?.optString("value").orEmpty()}. Calculated locally on this phone using embedded Python; no network connection was used."
                        } else {
                            "Local calculation failed: ${result.error ?: "unknown runtime error"}. No remote service was used."
                        })
                    }
                }
                return
            }
            normalizedCommand.startsWith("type ") -> {
                val textToType = question.trim().substringAfter(' ', "").trim()
                if (textToType.isBlank()) {
                    record(question, "Tell me the text to enter after 'type'.")
                } else {
                    val requested = JarvisAccessibilityService.requestTextEntryApproval(textToType, JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT) { result ->
                        val reply = when (result) {
                            true -> "Entered the text in the focused field. Nothing was submitted."
                            false -> "Text was not entered. The target field may have lost focus, may be a password field, or may not support text replacement."
                            null -> "Denied. No text was entered."
                        }
                        record("type $textToType", reply)
                    }
                    if (requested) {
                        record(question, "I placed a non-focusable approval panel over the current app. Approve once or deny; nothing is submitted.")
                    } else {
                        record(question, "I couldn't show the approval panel. Check that JARVIS Accessibility is enabled and try again.")
                    }
                }
                return
            }
            normalizedCommand.startsWith("tap ") -> {
                pendingTapTarget = question.substringAfter("tap ", "").trim().takeIf { it.isNotBlank() }
                record(question, "Review the requested screen tap in the approval prompt. JARVIS will only tap the matching visible control if you approve.")
                return
            }
        }
        val prepared = resolvePhoneAction(context, question)
        when {
            prepared?.first != null -> {
                pendingAction = prepared.first
                record(question, "I have prepared that phone action. Please review and approve it before I proceed.")
            }
            prepared != null -> record(question, prepared.second)
            activeSectionId == "research" -> {
                if (!AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))) {
                    record(question, "Offline-only mode is active. Web research is disabled and no browser or cloud AI request was made.")
                } else if (gatewayUrl.isBlank()) {
                    record(question, "Web research is unavailable until an HTTPS AI gateway is configured.")
                } else {
                    isThinking = true
                    val history = buildString {
                        if (activeUserProfile.isNotBlank()) {
                            append("USER PROFILE (saved by the user):\n")
                            append(activeUserProfile.trim())
                            append("\n\n")
                        }
                        append("RECENT CONVERSATION:\n")
                        append(conversationPersistencePolicy.persistable(messages).takeLast(20).joinToString("\n"))
                    }
                    scope.launch {
                        try {
                            val result = try {
                                withContext(Dispatchers.IO) {
                                    researchTools.research(gatewayUrl, question)
                                }
                            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                throw cancelled
                            } catch (error: Exception) {
                                JarvisToolResult(ok = false, error = error.message ?: "Browser research failed.")
                            }
                            val answer = if (!AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))) {
                                "Offline-only mode was enabled while research was running. Cloud research evidence was discarded and was not added to conversation memory."
                            } else if (!result.ok) {
                                "I couldn't complete live web research: ${result.error ?: "unknown browser error"}. I have not treated this as verified research."
                            } else {
                                val evidence = result.output?.optString("research").orEmpty()
                                try {
                                    withContext(Dispatchers.IO) {
                                        AiGatewayClient.reply(
                                            gatewayUrl,
                                            "Answer the user's research request using the browser evidence below. Preserve direct source URLs and dates when present. Clearly identify gaps or conflicting evidence; do not add unsupported facts.\n\nUSER QUESTION:\n$question\n\nBROWSER EVIDENCE:\n$evidence",
                                            history,
                                            "research"
                                        )
                                    }
                                } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                    throw cancelled
                                } catch (error: Exception) {
                                    if (!AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))) {
                                        "Offline-only mode was enabled while research was running. Cloud research evidence was discarded."
                                    } else {
                                        "Browser research completed, but the answer synthesis step failed: ${error.message ?: "unknown AI error"}.\n\nRaw browser evidence:\n$evidence"
                                    }
                                }
                            }
                            val safeAnswer = if (AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))) {
                                answer
                            } else {
                                "Offline-only mode was enabled while research was running. Cloud research output was discarded."
                            }
                            record(question, safeAnswer)
                        } finally {
                            isThinking = false
                        }
                    }
                }
            }
            else -> {
                val history = buildString {
                    if (activeUserProfile.isNotBlank()) {
                        append("USER PROFILE (saved by the user):\n")
                        append(activeUserProfile.trim())
                        append("\n\n")
                    }
                    append("RECENT CONVERSATION:\n")
                    append(conversationPersistencePolicy.persistable(messages).takeLast(20).joinToString("\n"))
                }
                val localPrompt = buildString {
                    append(history.takeLast(8_000))
                    append("\n\nUSER REQUEST:\n")
                    append(question)
                }.takeLast(10_000)

                if (aiModeName == "OFFLINE_ONLY") {
                    if (!localModelManager.isDownloaded() || !localModelVerified) {
                        record(question, "Offline-only mode is active, but the verified local model is not installed. Open Settings and download the offline model. No online AI, web research, or cloud speech was used.")
                    } else {
                        isThinking = true
                        scope.launch {
                            val answer = try {
                                Result.success(withContext(Dispatchers.IO) {
                                    AiRouter(
                                        GatewayOnlineAiProvider(gatewayUrl, "", activeSectionId),
                                        localAiProvider
                                    ).generate(localPrompt, AiMode.OFFLINE_ONLY).text
                                })
                            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                throw cancelled
                            } catch (error: Exception) {
                                Result.failure(error)
                            } finally {
                                isThinking = false
                            }
                            record(question, answer.getOrElse { error ->
                                "Offline JARVIS could not generate a response: ${error.message ?: "unknown local inference error"}. No online fallback was attempted."
                            })
                        }
                    }
                } else if (gatewayUrl.isBlank()) {
                    if (aiModeName == "AUTO" && localModelVerified) {
                        isThinking = true
                        scope.launch {
                            val answer = try {
                                Result.success(localAiProvider.generate(localPrompt))
                            } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                throw cancelled
                            } catch (error: Exception) {
                                Result.failure(error)
                            } finally {
                                isThinking = false
                            }
                            record(question, answer.getOrElse { error ->
                                "No online gateway is configured and local inference failed: ${error.message ?: "unknown error"}"
                            })
                        }
                    } else {
                        record(question, "Online AI is not configured yet. Paste your Cloudflare Worker URL into the AI gateway URL field above, or install the local model and choose Offline-only mode.")
                    }
                } else {
                    isThinking = true
                    scope.launch {
                        var answerCameFromCloud = false
                        val answer: Result<String> = try {
                            Result.success(withContext(Dispatchers.IO) {
                                val response = AiGatewayClient.chat(gatewayUrl, question, history, activeSectionId)
                                // A mode switch can race the final UI handoff after
                                // the gateway has returned; discard cloud output if
                                // Offline-only became active before the reply is used.
                                AiNetworkPolicy.requireOnlineAiEnabled(AiNetworkPolicy.readMode(settings))
                                val assessment = response.capabilityAssessment
                                val gaps = assessment?.optJSONArray("capabilityGaps")
                                val reply = if (gaps != null && gaps.length() > 0) {
                                    val goal = assessment?.optString("goal")?.takeIf { it.isNotBlank() } ?: question
                                    "I identified ${gaps.length()} missing JARVIS capabilities. No engineering mission was started. Ask explicitly to build and test missing internal capabilities; installation, account creation, client contact, submissions, contracts, payments and deployment still require separate approval.\n\n${response.reply}"
                                } else {
                                    response.reply
                                }
                                answerCameFromCloud = true
                                reply
                            })
                        } catch (cancelled: kotlinx.coroutines.CancellationException) {
                            throw cancelled
                        } catch (error: Exception) {
                            // Re-read the persisted choice here: the user may have
                            // switched to Online-only while the gateway request was in flight.
                            val currentAiMode = runCatching {
                                AiNetworkPolicy.readMode(settings)
                            }.getOrNull()
                            if (AiNetworkPolicy.isLocalAiAllowed(currentAiMode) && localModelVerified) {
                                try {
                                    Result.success(localAiProvider.generate(localPrompt))
                                } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                    throw cancelled
                                } catch (localError: Exception) {
                                    Result.failure(IllegalStateException(
                                        "Online AI failed (${error.message ?: "unknown error"}); local fallback also failed (${localError.message ?: "unknown error"}).",
                                        localError
                                    ))
                                }
                            } else {
                                Result.failure(error)
                            }
                        } finally {
                            isThinking = false
                        }
                        val safeAnswer = if (
                            answerCameFromCloud &&
                            !AiNetworkPolicy.isOnlineAiAllowed(AiNetworkPolicy.readMode(settings))
                        ) {
                            "Offline-only mode was enabled before the cloud reply could be displayed. The cloud response was discarded."
                        } else {
                            answer.getOrElse { error ->
                                "I couldn't reach the AI gateway: ${error.message ?: "unknown network error"}"
                            }
                        }
                        record(question, safeAnswer)
                    }
                }
            }
        }
    }

    voiceTranscriptHandler = { spoken ->
        selectedTab = "chat"
        val updated = (messages + "YOU: $spoken").takeLast(100)
        // Persist the utterance before acknowledging its durable inbox event.
        // If storage fails, throw so the inbox retains the event for a later retry.
        if (!persistConversation(updated)) {
            memoryError = memory.loadError
            throw IllegalStateException(memory.loadError ?: "Could not save the voice message.")
        }
        messages = updated
        input = spoken
        sendMessage()
    }

    val jarvisColors = darkColorScheme(
        primary = Color(0xFFF2F2F2),
        onPrimary = Color(0xFF090909),
        secondary = Color(0xFFBDBDBD),
        background = Color(0xFF050505),
        surface = Color(0xFF111111),
        surfaceVariant = Color(0xFF202020),
        onSurface = Color(0xFFF5F5F5),
        onSurfaceVariant = Color(0xFFB8B8B8)
    )

    MaterialTheme(colorScheme = jarvisColors) {
        Box(
            modifier = Modifier
                .fillMaxSize()
                .background(
                    Brush.verticalGradient(
                        listOf(Color(0xFF050505), Color(0xFF0B0B0B), Color(0xFF050505))
                    )
                )
        ) {
            Column(
                modifier = Modifier.fillMaxSize().padding(horizontal = 16.dp, vertical = 14.dp).then(if (selectedTab == "chat") Modifier else if (selectedTab == "home" || selectedTab == "settings" || selectedTab == "library" || selectedTab == "modules" || selectedTab == "section" || selectedTab == "agent") Modifier.verticalScroll(sectionHubScrollState) else Modifier),
                verticalArrangement = Arrangement.spacedBy(12.dp)
            ) {
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                        Text(
                            "J.A.R.V.I.S",
                            style = MaterialTheme.typography.headlineMedium,
                            color = Color(0xFFF5F5F5)
                        )
                        Text(
                            "Your personal assistant",
                            style = MaterialTheme.typography.labelSmall,
                            color = Color(0xFF9F9F9F)
                        )
                    }
                    Row(verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        val gatewayReached = gatewayTestStatus.startsWith("Gateway reached successfully.")
                        Surface(
                            shape = CircleShape,
                            color = if (gatewayReached) Color(0xFF323232) else Color(0xFF393939),
                            contentColor = if (gatewayReached) Color(0xFFD4D4D4) else Color(0xFFD6D6D6)
                        ) {
                            Text(
                                if (gatewayReached) "  ● GATEWAY REACHED  " else "  ● NOT VERIFIED  ",
                                modifier = Modifier.padding(horizontal = 8.dp, vertical = 7.dp),
                                style = MaterialTheme.typography.labelSmall
                            )
                        }
                        TextButton(
                            onClick = {
                                selectedTab = "settings"
                                showSettings = true
                            }
                        ) {
                            Text("⚙ Settings", color = Color(0xFFCECECE), style = MaterialTheme.typography.labelMedium)
                        }
                    }
                }

                Surface(shape = RoundedCornerShape(20.dp), color = Color(0xFF1C1C1C), modifier = Modifier.fillMaxWidth()) {
                    Row(
                        modifier = Modifier.fillMaxWidth().horizontalScroll(rememberScrollState()).padding(horizontal = 3.dp, vertical = 4.dp),
                        horizontalArrangement = Arrangement.Start,
                        verticalAlignment = androidx.compose.ui.Alignment.CenterVertically
                    ) {
                        listOf("home" to "Home", "chat" to "Chat", "modules" to "21 Sections", "agent" to "Agent", "library" to "Library", "tasks" to "Memory", "settings" to "Settings").forEach { (tab, label) ->
                            TextButton(onClick = {
                                selectedTab = tab
                                if (tab == "modules" || tab == "section" || tab == "chat") {
                                    scope.launch { sectionHubScrollState.scrollTo(0) }
                                }
                                showSettings = tab == "settings"
                                showRemember = tab == "tasks"
                                if (tab == "tasks") { memoryEntries = memory.load(); memoryError = memory.loadError }
                                if (tab == "agent") agentTasks = taskEngine.load()
                            }) {
                                Text(label, color = if (selectedTab == tab) Color(0xFFCECECE) else Color(0xFFA2A2A2), style = MaterialTheme.typography.labelMedium)
                            }
                        }
                    }
                }

                if (selectedTab == "chat" || selectedTab == "home") {
                    Card(colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF202020)), shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text("SCREEN ACCESS & PRIVACY", color = Color(0xFFE2E2E2), style = MaterialTheme.typography.labelMedium)
                            Text("Optional Android screen access can read visible screen text only when you ask, scroll or navigate on request, and enter exact text only after a separate approval. Password fields are excluded. It does not autonomously plan or execute screen actions.", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.bodySmall)
                            Text("Screen text may be included in this conversation and sent to your configured AI provider when Online AI mode is enabled. Offline-only mode blocks JARVIS-owned network AI. You can disable screen access at any time in Android Settings.", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.bodySmall)
                            TextButton(onClick = { showAccessibilityDisclosure = true }) {
                                Text(if (accessibilityConsentAccepted) "Review screen-access consent" else "Review & consent to optional screen access")
                            }
                            if (accessibilityConsentAccepted) {
                                TextButton(onClick = {
                                    val saved = runCatching { settings.edit().putBoolean(JarvisAccessibilityService.CONSENT_PREFERENCE_KEY, false).commit() }.getOrDefault(false)
                                    if (saved) accessibilityConsentAccepted = false
                                }) { Text("Withdraw screen-access consent") }
                            }
                        }
                    }
                }

                if (selectedTab == "chat" || selectedTab == "home") {
                    Card(colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF202020)), shape = RoundedCornerShape(16.dp), modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text("NOTIFICATION ACCESS & PRIVACY", color = Color(0xFFE2E2E2), style = MaterialTheme.typography.labelMedium)
                            Text("Optional notification access reads notification app names, titles and preview text. JARVIS keeps up to 30 recent notifications in process memory only and displays a digest only when you directly ask. Notification turns are excluded from saved chat history and AI prompt context.", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.bodySmall)
                            Text("Notification digests are never sent to the JARVIS AI gateway or cloud speech; spoken digests use an on-device voice only. You can withdraw consent here or disable notification access in Android Settings.", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.bodySmall)
                            Text(
                                when {
                                    !notificationConsentAccepted -> "Status: JARVIS notification disclosure is not accepted; reading is blocked."
                                    !notificationSystemAccessEnabled -> "Status: disclosure is accepted, but Android notification access is off; reading is blocked."
                                    else -> "Status: disclosure is accepted and Android notification access is enabled."
                                },
                                color = Color(0xFFC8C8C8),
                                style = MaterialTheme.typography.bodySmall
                            )
                            TextButton(onClick = { showNotificationDisclosure = true }) {
                                Text(if (notificationConsentAccepted) "Review notification-access consent" else "Review & consent to optional notification access")
                            }
                            if (notificationConsentAccepted) {
                                TextButton(onClick = {
                                    val saved = JarvisNotificationListener.setDisclosureConsent(context, false)
                                    // Close the in-memory UI gate immediately even if persistence reports failure.
                                    notificationConsentAccepted = false
                                    notificationSystemAccessEnabled = JarvisNotificationListener.isNotificationAccessEnabled(context)
                                    JarvisNotificationListener.digest(context)
                                    if (!saved) {
                                        gatewayTestStatus = "Notification-access consent withdrawal could not be saved. Reading is blocked in this session; also disable JARVIS in Android notification-access settings."
                                    }
                                }) { Text("Withdraw notification-access consent") }
                            }
                        }
                    }
                }

                if (selectedTab == "home") {
                    Card(
                        shape = RoundedCornerShape(30.dp),
                        colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1C1C1C)),
                        modifier = Modifier.fillMaxWidth()
                    ) {
                        Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp), horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text("YOUR PERSONAL AI", color = Color(0xFFA5A5A5), style = MaterialTheme.typography.labelSmall)
                                    Text("What can I do for you?", color = Color(0xFFF7F7F7), style = MaterialTheme.typography.headlineSmall)
                                }
                                Surface(shape = CircleShape, color = if (isThinking) Color(0xFF393939) else Color(0xFF343434)) {
                                    Text(if (isThinking) "WORKING" else "READY", Modifier.padding(horizontal = 12.dp, vertical = 8.dp), color = if (isThinking) Color(0xFFD6D6D6) else Color(0xFFCDCDCD), style = MaterialTheme.typography.labelSmall)
                                }
                            }
                            JarvisCore(isThinking = isThinking)
                            Text("One assistant for conversation, files, research and phone actions.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodyMedium)
                            Button(onClick = { selectedTab = "chat" }, Modifier.fillMaxWidth().height(54.dp), shape = RoundedCornerShape(18.dp)) {
                                Text("Open conversation  →", style = MaterialTheme.typography.titleMedium)
                            }
                            OutlinedButton(
                                onClick = {
                                    selectedTab = "chat"
                                    if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                                        voiceSessionActive = true; onStartVoice(voiceTranscriptHandler) { partial -> voicePartialText = partial }
                                    } else microphonePermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                },
                                Modifier.fillMaxWidth().height(50.dp), shape = RoundedCornerShape(18.dp)
                            ) { Text(if (voiceSessionActive) "Voice session active" else "Start voice call  •  🎙") }
                        }
                    }
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                        Card(Modifier.weight(1f), shape = RoundedCornerShape(22.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF242424))) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                Text("PERSONAL LIBRARY", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.labelSmall)
                                Text("Files & gallery", color = Color(0xFFF4F4F4), style = MaterialTheme.typography.titleMedium)
                                Text("Find your content", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                                TextButton(onClick = { selectedTab = "library" }) { Text("Open →") }
                            }
                        }
                        Card(Modifier.weight(1f), shape = RoundedCornerShape(22.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF242424))) {
                            Column(Modifier.padding(14.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                Text("WORKSPACE", color = Color(0xFFB1B1B1), style = MaterialTheme.typography.labelSmall)
                                Text("Activity & memory", color = Color(0xFFF4F4F4), style = MaterialTheme.typography.titleMedium)
                                Text("Your recent conversations", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                                TextButton(onClick = { selectedTab = "tasks"; showRemember = true; memoryEntries = memory.load() }) { Text("View →") }
                            }
                        }
                    }
                    Card(shape = RoundedCornerShape(22.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D)), modifier = Modifier.fillMaxWidth()) {
                        Column(Modifier.fillMaxWidth().padding(16.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text("QUICK ACTIONS", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.labelMedium)
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton(onClick = { selectedTab = "chat"; input = "Scan gallery" }, Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) { Text("Scan gallery") }
                                OutlinedButton(onClick = { selectedTab = "chat"; input = "Check notifications" }, Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) { Text("Notifications") }
                            }
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                OutlinedButton(onClick = { selectedTab = "chat"; input = "Read screen" }, Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) { Text("Read screen") }
                                OutlinedButton(onClick = { selectedTab = "chat"; input = "Scan files" }, Modifier.weight(1f), shape = RoundedCornerShape(14.dp)) { Text("Scan files") }
                            }
                        }
                    }
                }
                if (selectedTab == "agent") {
                    Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween, verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                        Text("AUTONOMOUS WORKSPACE", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.titleMedium)
                        TextButton(onClick = { agentTasks = taskEngine.load(); taskLedgerError = taskEngine.loadError }) { Text("Refresh") }
                    }
                    Text("Background tasks are persisted by WorkManager and the encrypted task ledger. JARVIS can research, reason and draft while the app is closed. Sending, publishing, deleting, purchasing and phone actions are not performed by this worker.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                    taskLedgerError?.let { warning ->
                        Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF38251C))) {
                            Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                                Text("TASK DATA NEEDS ATTENTION", color = Color(0xFFFFC28A), style = MaterialTheme.typography.labelLarge)
                                Text(warning, color = Color(0xFFF0D7C2), style = MaterialTheme.typography.bodySmall)
                                Text("JARVIS has preserved the stored data and blocked writes to avoid overwriting it. Do not clear app data or reinstall until this is investigated.", color = Color(0xFFF0D7C2), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                    Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(18.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D))) {
                        Column(Modifier.fillMaxWidth().padding(14.dp), verticalArrangement = Arrangement.spacedBy(10.dp)) {
                            OutlinedTextField(value = newTaskTitle, onValueChange = { newTaskTitle = it }, modifier = Modifier.fillMaxWidth(), label = { Text("Add a task for JARVIS to track") }, placeholder = { Text("e.g. Prepare my scholarship shortlist") }, minLines = 2, maxLines = 3)
                            Button(enabled = newTaskTitle.isNotBlank(), onClick = {
                                runCatching { taskEngine.create(newTaskTitle) }.onSuccess {
                                    newTaskTitle = ""
                                    agentTasks = taskEngine.load()
                                }
                            }, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp)) { Text("Save task") }
                            OutlinedTextField(
                                value = planGoal,
                                onValueChange = { planGoal = it },
                                modifier = Modifier.fillMaxWidth(),
                                label = { Text("Give JARVIS a goal to plan") },
                                placeholder = { Text("e.g. Build a fully sourced scholarship shortlist") },
                                minLines = 2,
                                maxLines = 3
                            )
                            Button(
                                enabled = planGoal.isNotBlank() && gatewayUrl.isNotBlank() && !isPlanning,
                                onClick = {
                                    val goal = planGoal.trim()
                                    isPlanning = true
                                    planStatus = "JARVIS is breaking the goal into actionable steps…"
                                    scope.launch {
                                        val result = withContext(Dispatchers.IO) {
                                            runCatching {
                                                AiGatewayClient.reply(
                                                    gatewayUrl,
                                                    "Create a practical execution plan for this goal: $goal. Return 4 to 8 concrete, ordered, independently trackable steps. Output ONLY a numbered list, one action per line. Do not claim to perform any action, access private accounts, send messages, spend money, or change data. Mark steps that will later require user approval in the wording.",
                                                    "You are JARVIS's task planner. Plans must be realistic, testable, and safe. Do not invent completed work."
                                                )
                                            }
                                        }
                                        result.onSuccess { response ->
                                            val steps = response.lines().filter {
                                                it.trim().matches(Regex("^(?:[0-9]+[.)]|[-*•])\\s+.+"))
                                            }
                                            runCatching { taskEngine.createPlan(goal, steps) }
                                                .onSuccess { created ->
                                                    planStatus = "Created " + created.size + " trackable steps. Nothing has been executed yet."
                                                    planGoal = ""
                                                    agentTasks = taskEngine.load()
                                                }
                                                .onFailure { error ->
                                                    planStatus = "Couldn't save the plan: " + (error.message ?: "invalid plan response")
                                                }
                                        }.onFailure { error ->
                                            planStatus = "Planning failed: " + (error.message ?: "AI gateway unavailable")
                                        }
                                        isPlanning = false
                                    }
                                },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(14.dp)
                            ) { Text(if (isPlanning) "Planning…" else "Create AI task plan") }
                            if (planStatus.isNotBlank()) {
                                Text(planStatus, color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                            }
                        }
                    }
                    if (agentTasks.isEmpty()) {
                        Text("No tracked tasks yet. Add one above; JARVIS will keep its status on this device.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodyMedium)
                    } else {
                        agentTasks.sortedByDescending { it.updatedAt }.forEach { task ->
                            Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D))) {
                                Column(Modifier.fillMaxWidth().padding(13.dp), verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text(task.title, color = Color(0xFFF3F3F3), style = MaterialTheme.typography.titleSmall)
                                    Text(task.status.name.replace('_', ' '), color = if (task.status == JarvisTaskStatus.COMPLETED) Color(0xFFC8C8C8) else Color(0xFFD6D6D6), style = MaterialTheme.typography.labelSmall)
                                    if (task.status == JarvisTaskStatus.COMPLETED && task.notes.isNotBlank()) {
                                        Text(task.notes.take(700), color = Color(0xFFC4C4C4), style = MaterialTheme.typography.bodySmall)
                                    }
                                    Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
                                        if (task.status == JarvisTaskStatus.WAITING_FOR_APPROVAL) {
                                            TextButton(onClick = { pendingTaskApproval = task }) { Text("Review approval") }
                                        } else if (task.status == JarvisTaskStatus.PLANNED || task.status == JarvisTaskStatus.FAILED || task.status == JarvisTaskStatus.CANCELLED) {
                                            TextButton(onClick = {
                                                if (JarvisTaskApprovalPolicy.requiresApproval(task.title + " " + task.notes)) {
                                                    val waiting = taskEngine.updateStatus(task.id, JarvisTaskStatus.WAITING_FOR_APPROVAL)
                                                    pendingTaskApproval = waiting
                                                } else {
                                                    taskEngine.updateStatus(task.id, JarvisTaskStatus.IN_PROGRESS)
                                                    JarvisTaskScheduler.enqueue(context, task.id)
                                                }
                                                agentTasks = taskEngine.load()
                                            }) { Text("Run in background") }
                                        }
                                        if (task.status == JarvisTaskStatus.IN_PROGRESS) {
                                            TextButton(onClick = {
                                                JarvisTaskScheduler.cancel(context, task.id)
                                                taskEngine.updateStatus(task.id, JarvisTaskStatus.CANCELLED, "Cancelled by the user.")
                                                agentTasks = taskEngine.load()
                                            }) { Text("Cancel") }
                                        }
                                        TextButton(onClick = { taskEngine.delete(task.id); agentTasks = taskEngine.load() }) { Text("Delete") }
                                    }
                                }
                            }
                        }
                    }
                }

                if (selectedTab == "modules") {
                    Text("JARVIS 3.0 • 21 SYSTEM SECTIONS", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.titleMedium)
                    Text("Choose one of 21 AI specialist workspaces. Each routes requests through JARVIS’s shared brain with domain-specific operating rules; external services still require their own connections and permissions.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                    JarvisSections.all.forEachIndexed { index, section ->
                        Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(18.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D))) {
                            Row(modifier = Modifier.fillMaxWidth().padding(14.dp), horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = androidx.compose.ui.Alignment.CenterVertically) {
                                Surface(shape = RoundedCornerShape(12.dp), color = Color(0xFF303030)) {
                                    Text(String.format(Locale.US, "%02d", index + 1), modifier = Modifier.padding(horizontal = 12.dp, vertical = 10.dp), color = Color(0xFFC8C8C8), style = MaterialTheme.typography.titleSmall)
                                }
                                Column(Modifier.weight(1f), verticalArrangement = Arrangement.spacedBy(4.dp)) {
                                    Text(section.name, color = Color(0xFFF3F3F3), style = MaterialTheme.typography.titleSmall)
                                    Text(section.description, color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                                    Text(if (section.status == SectionStatus.FOUNDATION) "CONNECTED FOUNDATION" else "AI SPECIALIST WORKSPACE • SHARED BRAIN", color = if (section.status == SectionStatus.FOUNDATION) Color(0xFFC8C8C8) else Color(0xFFD6D6D6), style = MaterialTheme.typography.labelSmall)
                                }
                                TextButton(onClick = { activeSectionId = section.id; selectedTab = "section" }) { Text("Open") }
                            }
                        }
                    }
                }

                if (selectedTab == "section") {
                    val section = activeSectionId?.let { JarvisSections.find(it) }
                    if (section == null) {
                        Text("Choose a section from the 21-section hub.", color = Color(0xFFAEAEAE))
                        OutlinedButton(onClick = { selectedTab = "modules" }) { Text("Back to sections") }
                    } else {
                        OutlinedButton(onClick = { selectedTab = "modules"; scope.launch { sectionHubScrollState.scrollTo(0) } }, shape = RoundedCornerShape(14.dp)) { Text("← All 21 sections") }
                        Card(modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(24.dp), colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF222222))) {
                            Column(Modifier.fillMaxWidth().padding(18.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                                Text("SPECIALIST WORKSPACE", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.labelSmall)
                                Text(section.name, color = Color(0xFFF3F3F3), style = MaterialTheme.typography.headlineSmall)
                                Text(section.description, color = Color(0xFFC4C4C4), style = MaterialTheme.typography.bodyMedium)
                                Surface(shape = RoundedCornerShape(50.dp), color = if (section.status == SectionStatus.FOUNDATION) Color(0xFF343434) else Color(0xFF393939)) {
                                    Text(if (section.status == SectionStatus.FOUNDATION) "FOUNDATION CONNECTED" else "AI SPECIALIST WORKSPACE • SHARED BRAIN", modifier = Modifier.padding(horizontal = 12.dp, vertical = 8.dp), color = if (section.status == SectionStatus.FOUNDATION) Color(0xFFC8C8C8) else Color(0xFFD6D6D6), style = MaterialTheme.typography.labelSmall)
                                }
                                Text("QUICK ACTIONS", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.labelMedium)
                                JarvisSections.actions(section.id).forEach { action ->
                                    OutlinedButton(onClick = { selectedTab = "chat"; input = action }, modifier = Modifier.fillMaxWidth(), shape = RoundedCornerShape(14.dp)) {
                                        Text(action, modifier = Modifier.fillMaxWidth())
                                    }
                                }
                                Button(onClick = { selectedTab = "chat"; input = "Work in the " + section.name + " section. " + section.description + " Help me with the next practical task." }, modifier = Modifier.fillMaxWidth().height(52.dp), shape = RoundedCornerShape(16.dp)) {
                                    Text("Continue with JARVIS  →")
                                }
                            }
                        }
                        Text("Section actions use JARVIS's shared assistant and existing permissions. A screen does not imply that an external service or background automation is already connected.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodySmall)
                    }
                }

                if (showSettings) {
                    Card(
                        shape = RoundedCornerShape(18.dp),
                        colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1B1B1B))
                    ) {
                        Column(
                            modifier = Modifier.fillMaxWidth().padding(14.dp),
                            verticalArrangement = Arrangement.spacedBy(10.dp)
                        ) {
                            Text("INTELLIGENCE", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                            Box(modifier = Modifier.fillMaxWidth()) {
                                OutlinedButton(
                                    onClick = { aiModeMenuExpanded = true },
                                    modifier = Modifier.fillMaxWidth(),
                                    shape = RoundedCornerShape(12.dp)
                                ) {
                                    Text("AI mode: " + when (aiModeName) {
                                        "ONLINE_ONLY" -> "Online only"
                                        "OFFLINE_ONLY" -> "Offline only"
                                        else -> "Automatic (online first)"
                                    })
                                }
                                androidx.compose.material3.DropdownMenu(
                                    expanded = aiModeMenuExpanded,
                                    onDismissRequest = { aiModeMenuExpanded = false }
                                ) {
                                    listOf(
                                        "AUTO" to "Automatic — online first, local fallback",
                                        "ONLINE_ONLY" to "Online only — use connected AI gateway",
                                        "OFFLINE_ONLY" to "Offline only — block JARVIS cloud AI"
                                    ).forEach { (mode, label) ->
                                        androidx.compose.material3.DropdownMenuItem(
                                            text = { Text(label) },
                                            onClick = {
                                                aiModeName = mode
                                                settings.edit().putString("ai_mode", mode).apply()
                                                aiModeMenuExpanded = false
                                            }
                                        )
                                    }
                                }
                            }
                            Text(
                                when (aiModeName) {
                                    "OFFLINE_ONLY" -> "Offline-only blocks JARVIS gateway calls, browser research, cloud AI and cloud speech. Voice recognition uses Android's on-device recognizer only; if unavailable, the call stops. Android local text-to-speech is used only if an offline English or Urdu voice is installed. Model downloads and updates are blocked; temporarily switch to Automatic or Online-only to download, then return to Offline-only."
                                    "ONLINE_ONLY" -> "Uses the connected JARVIS AI gateway. It does not fall back to local inference."
                                    else -> "Uses the connected AI gateway first and falls back to the verified local model when online AI fails."
                                },
                                color = Color(0xFFB2B2B2),
                                style = MaterialTheme.typography.bodySmall
                            )
                            Text(
                                if (localModelVerified) "Offline model: verified and ready (Qwen3 0.6B, INT4)"
                                else "Offline model: not installed or not yet integrity-verified",
                                color = Color(0xFFB2B2B2),
                                style = MaterialTheme.typography.bodySmall
                            )
                            OutlinedButton(
                                onClick = {
                                    if (!localModelDownloadActive) {
                                        localModelDownloadActive = true
                                        if (aiModeName == "OFFLINE_ONLY") {
                                            localModelDownloadStatus = "Verifying the installed model locally…"
                                            scope.launch {
                                                try {
                                                    localModelVerified = withContext(Dispatchers.IO) {
                                                        localModelManager.verifyInstalledModel()
                                                    }
                                                    localModelDownloadStatus = if (localModelVerified) {
                                                        "Installed model passed its local SHA-256 integrity check."
                                                    } else {
                                                        "No valid offline model is installed. Switch to Automatic or Online-only to download it."
                                                    }
                                                } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                                    throw cancelled
                                                } catch (error: Exception) {
                                                    localModelVerified = false
                                                    localModelDownloadStatus = "Local model verification failed: ${error.message ?: "unknown error"}."
                                                } finally {
                                                    localModelDownloadActive = false
                                                }
                                            }
                                        } else {
                                            val resumeBytes = localModelManager.partialDownloadBytes()
                                            localModelDownloadPercent =
                                                ((resumeBytes * 100L) / LocalModelManager.MODEL_SIZE_BYTES).toInt()
                                            localModelDownloadStatus = if (resumeBytes > 0L) {
                                                "Resuming the pinned model from ${resumeBytes / (1024 * 1024)} MiB…"
                                            } else {
                                                "Downloading the pinned 328 MiB model…"
                                            }
                                            scope.launch {
                                                try {
                                                    localModelManager.download { downloaded, total ->
                                                        withContext(Dispatchers.Main) {
                                                            localModelDownloadPercent =
                                                                ((downloaded * 100L) / total.coerceAtLeast(1L)).toInt()
                                                        }
                                                    }
                                                    localModelVerified = true
                                                    localModelDownloadStatus = "Model downloaded and SHA-256 verified. Offline inference is ready."
                                                } catch (cancelled: kotlinx.coroutines.CancellationException) {
                                                    throw cancelled
                                                } catch (error: Exception) {
                                                    localModelVerified = false
                                                    localModelDownloadStatus =
                                                        "Model download failed safely: ${error.message ?: "unknown error"}. Retry from Settings."
                                                } finally {
                                                    localModelDownloadActive = false
                                                }
                                            }
                                        }
                                    }
                                },
                                // Verification is entirely local, so it must remain
                                // available in Offline-only even when the model is not yet
                                // verified (or startup verification previously failed).
                                enabled = !localModelDownloadActive,
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) {
                                Text(
                                    when {
                                        localModelDownloadActive -> "Working… $localModelDownloadPercent%"
                                        aiModeName == "OFFLINE_ONLY" && localModelManager.isDownloaded() -> "Verify installed offline model"
                                        aiModeName == "OFFLINE_ONLY" -> "Switch to Automatic to download model"
                                        localModelVerified -> "Verify / reinstall offline model"
                                        localModelManager.partialDownloadBytes() > 0L -> "Resume offline model download"
                                        else -> "Download offline model (328 MiB)"
                                    }
                                )
                            }
                            if (localModelDownloadStatus.isNotBlank()) {
                                Text(localModelDownloadStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                            }
                            androidx.compose.material3.HorizontalDivider(color = Color(0xFF3F3F3F))
                            Text("VOICE", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                            Text(
                                "Natural conversational voice when online; the best installed Android voice is used offline.",
                                color = Color(0xFFB2B2B2),
                                style = MaterialTheme.typography.bodySmall
                            )
                            Box(modifier = Modifier.fillMaxWidth()) {
                                OutlinedButton(
                                    onClick = { voiceMenuExpanded = true },
                                    modifier = Modifier.fillMaxWidth(),
                                    shape = RoundedCornerShape(12.dp)
                                ) { Text("Voice style: " + when (voiceChoice) {
                                    "Achird" -> "Friendly & natural"
                                    "Algieba" -> "Smooth & natural"
                                    "Aoede" -> "Warm & conversational"
                                    "Kore" -> "Calm & clear"
                                    "Leda" -> "Gentle"
                                    "Zephyr" -> "Bright"
                                    "Charon" -> "Informative"
                                    "Puck" -> "Upbeat"
                                    else -> voiceChoice
                                }) }
                                androidx.compose.material3.DropdownMenu(
                                    expanded = voiceMenuExpanded,
                                    onDismissRequest = { voiceMenuExpanded = false }
                                ) {
                                    listOf("Achird", "Algieba", "Aoede", "Kore", "Leda", "Zephyr", "Charon", "Puck").forEach { voice ->
                                        androidx.compose.material3.DropdownMenuItem(
                                            text = { Text(when (voice) {
                                                "Achird" -> "Achird — friendly & natural (recommended)"
                                                "Algieba" -> "Algieba — smooth & natural"
                                                "Aoede" -> "Aoede — warm & conversational"
                                                "Kore" -> "Kore — calm & clear"
                                                "Leda" -> "Leda — gentle"
                                                "Zephyr" -> "Zephyr — bright"
                                                "Charon" -> "Charon — informative"
                                                else -> "Puck — upbeat"
                                            }) },
                                            onClick = {
                                                voiceChoice = voice
                                                settings.edit().putString("jarvis_voice", voice).apply()
                                                voiceMenuExpanded = false
                                            }
                                        )
                                    }
                                }
                            }
                            OutlinedButton(
                                onClick = { onSpeak("Hello. I'm JARVIS. You can speak naturally, and you can interrupt me when you need to.") },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) { Text("Preview voice") }
                            androidx.compose.material3.HorizontalDivider(color = Color(0xFF3F3F3F))
                            OutlinedTextField(
                                value = gatewayUrl,
                                onValueChange = {
                                    gatewayUrl = it
                                    settings.edit().putString("ai_gateway_url", it.trim()).apply()
                                },
                                modifier = Modifier.fillMaxWidth(),
                                label = { Text("AI gateway URL") },
                                placeholder = { Text("https://your-worker.workers.dev") },
                                singleLine = true
                            )
                            Button(
                                onClick = {
                                    gatewayTestStatus = "Testing connection from the JARVIS app…"
                                    scope.launch {
                                        val result = withContext(Dispatchers.IO) {
                                            runCatching { AiGatewayClient.checkHealth(gatewayUrl) }
                                        }
                                        gatewayTestStatus = result.fold(
                                            onSuccess = { it },
                                            onFailure = { error ->
                                                "App-side connection failed: ${error.javaClass.simpleName}: ${error.message ?: "no details"}"
                                            }
                                        )
                                    }
                                },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(14.dp)
                            ) { Text("Test gateway connection") }
                            if (gatewayTestStatus.isNotBlank()) {
                                Text(
                                    gatewayTestStatus,
                                    color = Color(0xFFC0C0C0),
                                    style = MaterialTheme.typography.bodySmall
                                )
                            }

                            androidx.compose.material3.HorizontalDivider(color = Color(0xFF3F3F3F))
                            Text("DEVICE ACCESS", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                            Text(
                                "These are real Android services, not simulated toggles. Enable each service in the system screen. Screen text and notification contents are read only when you explicitly ask JARVIS to inspect them.",
                                color = Color(0xFFB2B2B2),
                                style = MaterialTheme.typography.bodySmall
                            )
                            Text(
                                if (notificationSystemAccessEnabled) {
                                    "Android notification-listener access: enabled."
                                } else {
                                    "Android notification-listener access: disabled."
                                },
                                color = Color(0xFFC8C8C8),
                                style = MaterialTheme.typography.bodySmall
                            )
                            OutlinedButton(
                                onClick = { showAccessibilityDisclosure = true },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) { Text(if (JarvisAccessibilityService.isRunning()) "Review screen-access disclosure" else "Review & enable screen access") }
                            OutlinedButton(
                                onClick = { showNotificationDisclosure = true },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) { Text(if (notificationConsentAccepted) "Review notification-access consent" else "Review & enable notification access") }
                            Text(
                                "After enabling, return to JARVIS and try: “read screen”, “check notifications”, “scroll down”, “go back”, or “tap Search”. Taps always require a separate approval.",
                                color = Color(0xFFA6A6A6),
                                style = MaterialTheme.typography.bodySmall
                            )

                            androidx.compose.material3.HorizontalDivider(color = Color(0xFF3F3F3F))
                            Text("PERSONAL FILES & GALLERY", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                            Text(
                                "Gallery indexing reads file names, sizes and dates only. Shared-folder access lets JARVIS list files and read supported plain-text documents. You choose the folder once; Android still protects private app data.",
                                color = Color(0xFFB2B2B2),
                                style = MaterialTheme.typography.bodySmall
                            )
                            OutlinedButton(
                                onClick = { requestGalleryAccess() },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) { Text("Grant gallery access") }
                            OutlinedButton(
                                onClick = { folderPicker.launch(null) },
                                modifier = Modifier.fillMaxWidth(),
                                shape = RoundedCornerShape(12.dp)
                            ) { Text(if (JarvisPersonalLibrary.savedFolder(context) != null) "Change shared folder" else "Choose a folder for JARVIS") }
                            if (libraryStatus.isNotBlank()) {
                                Text(libraryStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                            }
                            Text(
                                "Commands: “scan gallery”, “scan files”, “read file report.txt”. PDF and Office document extraction, photo OCR and continuous voice calling are still under development.",
                                color = Color(0xFFA6A6A6),
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                    }

                }

                if (updateStatus.isNotBlank()) {
                    Text(updateStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                }

                if (selectedTab == "tasks" || showRemember) {
                    Card(
                        shape = RoundedCornerShape(24.dp),
                        colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xCC1A1A1A)),
                        modifier = Modifier.weight(1f).fillMaxWidth()
                    ) {
                        LazyColumn(
                            modifier = Modifier.fillMaxSize().padding(14.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp)
                        ) {
                            item {
                                Column(verticalArrangement = Arrangement.spacedBy(9.dp)) {
                                    Text("PERSONAL PROFILE", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                                    Text("Review and edit what JARVIS remembers about you. Nothing is sent to online AI until you save. The saved profile is encrypted on this device and included with online chat requests.", color = Color(0xFFB2B2B2), style = MaterialTheme.typography.bodySmall)
                                    OutlinedTextField(
                                        value = userProfile,
                                        onValueChange = { userProfile = it; profileStatus = "" },
                                        modifier = Modifier.fillMaxWidth(),
                                        label = { Text("Your information and goals") },
                                        minLines = 5,
                                        maxLines = 10
                                    )
                                    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                                        Button(onClick = {
                                            val profileToSave = userProfile.trim()
                                            runCatching { profileMemory.save(profileToSave) }
                                                .onSuccess {
                                                    userProfile = profileToSave
                                                    activeUserProfile = profileToSave
                                                    profileStatus = "Personal profile saved securely and enabled for online chat."
                                                }
                                                .onFailure { error -> profileStatus = error.message ?: "Could not save profile." }
                                        }, shape = RoundedCornerShape(12.dp)) { Text("Save profile") }
                                        OutlinedButton(onClick = {
                                            profileMemory.clear()
                                            userProfile = ""
                                            activeUserProfile = ""
                                            profileStatus = "Saved profile cleared from this device and removed from online context."
                                        }, shape = RoundedCornerShape(12.dp)) { Text("Clear") }
                                    }
                                    if (profileStatus.isNotBlank()) Text(profileStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                                    Surface(shape = RoundedCornerShape(14.dp), color = Color(0xFF272727), modifier = Modifier.fillMaxWidth()) {
                                        Text(if (activeUserProfile.isBlank()) "Profile status: not saved" else "Profile status: saved and active for online chat", modifier = Modifier.padding(12.dp), color = Color(0xFFB2B2B2), style = MaterialTheme.typography.bodySmall)
                                    }
                                }
                            }
                            item {
                                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                                    Text("CONVERSATION MEMORY", color = Color(0xFFC6C6C6), style = MaterialTheme.typography.labelMedium)
                                    Text("${memoryEntries.size} encrypted messages stored on this device", color = Color(0xFFB2B2B2), style = MaterialTheme.typography.bodySmall)
                                    OutlinedTextField(value = rememberSearch, onValueChange = { rememberSearch = it }, modifier = Modifier.fillMaxWidth(), singleLine = true, placeholder = { Text("Search remembered conversations…") }, label = { Text("Search memory") })
                                }
                            }
                            val filteredMemory = memoryEntries.asReversed().filter { it.contains(rememberSearch.trim(), ignoreCase = true) }
                            if (filteredMemory.isEmpty()) {
                                item { Text(if (rememberSearch.isBlank()) "No saved conversations yet. Your chats will appear here." else "No memories match your search.", color = Color(0xFFB2B2B2), style = MaterialTheme.typography.bodyMedium) }
                            } else {
                                items(filteredMemory) { entry ->
                                    val isJarvisEntry = entry.startsWith("JARVIS:")
                                    Surface(shape = RoundedCornerShape(16.dp), color = if (isJarvisEntry) Color(0xFF282828) else Color(0xFF2D2D2D), modifier = Modifier.fillMaxWidth()) {
                                        Column(modifier = Modifier.padding(13.dp), verticalArrangement = Arrangement.spacedBy(5.dp)) {
                                            Text(if (isJarvisEntry) "JARVIS RESPONSE" else "YOUR MESSAGE", color = if (isJarvisEntry) Color(0xFFC6C6C6) else Color(0xFFBBBBBB), style = MaterialTheme.typography.labelSmall)
                                            Text(entry.substringAfter(":"), color = Color(0xFFF3F3F3), style = MaterialTheme.typography.bodyMedium)
                                        }
                                    }
                                }
                            }
                        }
                    }
                } else if (selectedTab == "library") {
                    Card(
                        shape = RoundedCornerShape(24.dp),
                        colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D)),
                        modifier = Modifier.weight(1f).fillMaxWidth()
                    ) {
                        Column(Modifier.fillMaxSize().padding(18.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                            Text("PERSONAL LIBRARY", color = Color(0xFFC8C8C8), style = MaterialTheme.typography.labelMedium)
                            Text("Your files, within your control.", color = Color(0xFFF4F4F4), style = MaterialTheme.typography.headlineSmall)
                            Text("Connect your gallery or share a folder once. JARVIS can index available gallery metadata, list shared files, read supported text files, and open matching files.", color = Color(0xFFAEAEAE), style = MaterialTheme.typography.bodyMedium)
                            Button(onClick = { requestGalleryAccess(); libraryStatus = "Review Android's media permission prompt." }, Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) { Text("Connect gallery") }
                            OutlinedButton(onClick = { folderPicker.launch(null) }, Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) { Text(if (JarvisPersonalLibrary.savedFolder(context) != null) "Change shared folder" else "Choose folder") }
                            OutlinedButton(onClick = { input = "Scan gallery"; selectedTab = "chat" }, Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) { Text("Index gallery") }
                            OutlinedButton(onClick = { input = "Scan files"; selectedTab = "chat" }, Modifier.fillMaxWidth(), shape = RoundedCornerShape(16.dp)) { Text("Index shared files") }
                            if (libraryStatus.isNotBlank()) Text(libraryStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                            Text("Private app data remains protected by Android. JARVIS only reads media and folders you authorize.", color = Color(0xFFA6A6A6), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                } else if (selectedTab == "chat") {
                memoryError?.let { warning ->
                    Card(
                        modifier = Modifier.fillMaxWidth(),
                        shape = RoundedCornerShape(14.dp),
                        colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF38251C))
                    ) {
                        Column(Modifier.fillMaxWidth().padding(12.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                            Text("CONVERSATION MEMORY NEEDS ATTENTION", color = Color(0xFFFFC28A), style = MaterialTheme.typography.labelLarge)
                            Text(warning, color = Color(0xFFF0D7C2), style = MaterialTheme.typography.bodySmall)
                            Text("JARVIS preserved the stored ciphertext and blocked overwriting it. Do not clear app data or reinstall until this is investigated.", color = Color(0xFFF0D7C2), style = MaterialTheme.typography.bodySmall)
                        }
                    }
                }
                Card(
                    shape = RoundedCornerShape(0.dp),
                    colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color.Transparent),
                    modifier = Modifier.weight(1f).fillMaxWidth()
                ) {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier.fillMaxSize().padding(14.dp),
                        verticalArrangement = Arrangement.spacedBy(12.dp)
                    ) {
                        items(messages) { line ->
                            val isJarvis = line.startsWith("JARVIS:")
                            Row(
                                modifier = Modifier.fillMaxWidth(),
                                horizontalArrangement = if (isJarvis) Arrangement.Start else Arrangement.End
                            ) {
                                Surface(
                                    shape = if (isJarvis) RoundedCornerShape(0.dp) else RoundedCornerShape(18.dp),
                                    color = if (isJarvis) Color.Transparent else Color(0xFF242424),
                                    modifier = Modifier.fillMaxWidth(if (isJarvis) 1f else 0.92f)
                                ) {
                                    Column(modifier = Modifier.padding(
                                        horizontal = if (isJarvis) 2.dp else 14.dp,
                                        vertical = if (isJarvis) 6.dp else 11.dp
                                    )) {
                                        Text(
                                            if (isJarvis) "JARVIS" else "YOU",
                                            color = if (isJarvis) Color(0xFFC6C6C6) else Color(0xFFBBBBBB),
                                            style = MaterialTheme.typography.labelSmall
                                        )
                                        Spacer(modifier = Modifier.height(4.dp))
                                        Text(
                                            if (isJarvis) line.removePrefix("JARVIS:").trim()
                                            else line.removePrefix("YOU:").trim(),
                                            color = Color(0xFFF3F3F3),
                                            style = MaterialTheme.typography.bodyLarge
                                        )
                                        if (isJarvis) {
                                            TextButton(
                                                onClick = {
                                                    clipboardManager.setText(
                                                        AnnotatedString(line.removePrefix("JARVIS:").trim())
                                                    )
                                                    Toast.makeText(context, "JARVIS response copied", Toast.LENGTH_SHORT).show()
                                                },
                                                modifier = Modifier.align(androidx.compose.ui.Alignment.End)
                                            ) {
                                                Text("Copy reply")
                                            }
                                        }
                                    }
                                }
                            }
                        }
                        if (isThinking) {
                            item {
                                Text(
                                    "JARVIS is thinking…",
                                    color = Color(0xFFC6C6C6),
                                    style = MaterialTheme.typography.bodyMedium
                                )
                            }
                        }
                    }
                }
                }

                if (selectedTab == "chat") Card(
                    shape = RoundedCornerShape(26.dp),
                    colors = androidx.compose.material3.CardDefaults.cardColors(containerColor = Color(0xFF1D1D1D))
                ) {
                    Column(
                        modifier = Modifier.fillMaxWidth().padding(12.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        if (voiceSessionActive) {
                            Surface(
                                shape = RoundedCornerShape(20.dp),
                                color = Color(0xFF343434),
                                modifier = Modifier.fillMaxWidth()
                            ) {
                                Row(
                                    modifier = Modifier.fillMaxWidth().padding(14.dp),
                                    verticalAlignment = androidx.compose.ui.Alignment.CenterVertically,
                                    horizontalArrangement = Arrangement.SpaceBetween
                                ) {
                                    Column(verticalArrangement = Arrangement.spacedBy(3.dp)) {
                                        Text("LIVE VOICE SESSION", color = Color(0xFFDCDCDC), style = MaterialTheme.typography.labelMedium)
                                        Text(voicePartialText.ifBlank { voiceSessionStatus }, color = Color(0xFFF3F3F3), style = MaterialTheme.typography.bodySmall, maxLines = 2)
                                    }
                                    TextButton(onClick = { onStopVoice(); voiceSessionActive = false }) { Text("End call") }
                                }
                            }
                        }
                        OutlinedTextField(
                            value = input,
                            onValueChange = { input = it },
                            modifier = Modifier.fillMaxWidth(),
                            label = { Text("Message your assistant…") },
                            maxLines = 3
                        )
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            OutlinedButton(
                                onClick = {
                                    if (voiceSessionActive) {
                                        onStopVoice()
                                        voiceSessionActive = false
                                    } else if (context.checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) {
                                        voiceSessionActive = true
                                        onStartVoice(voiceTranscriptHandler) { partial -> voicePartialText = partial }
                                    } else {
                                        microphonePermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
                                    }
                                },
                                modifier = Modifier.weight(1f),
                                shape = RoundedCornerShape(14.dp)
                            ) { Text(if (voiceSessionActive) "End voice chat" else "🎙  Voice chat") }
                            Button(
                                onClick = { sendMessage() },
                                modifier = Modifier.weight(1f),
                                enabled = !isThinking,
                                shape = RoundedCornerShape(14.dp)
                            ) { Text(if (isThinking) "Thinking…" else "Send  ➤") }
                        }
                        OutlinedButton(
                            onClick = { webAgentStatus = ""; showWebAgentDialog = true },
                            modifier = Modifier.fillMaxWidth(),
                            enabled = !isThinking && !isRunningWebAgent,
                            shape = RoundedCornerShape(14.dp)
                        ) { Text("🌐  Browser & Research") }
                    }
                }


            }
        }
    }

    if (showAccessibilityDisclosure) {
        AlertDialog(
            onDismissRequest = { showAccessibilityDisclosure = false },
            title = { Text("Before enabling JARVIS screen access") },
            text = {
                Text("JARVIS uses Android Accessibility only for actions you directly request, such as reading visible screen text, scrolling, going back, or entering exact text after a separate approval. It does not use this service to autonomously plan or execute screen actions. Visible screen text can contain sensitive information and may be included in the current conversation. If Online AI mode is enabled, conversation content may be sent to your configured AI provider; Offline-only mode blocks JARVIS-owned network AI. Password fields are excluded from screen reading and text entry. You can disable this service at any time in Android Settings. JARVIS is a general-purpose assistant, not an accessibility tool whose primary purpose is disability support.")
            },
            confirmButton = {
                TextButton(onClick = {
                    val saved = runCatching { settings.edit().putBoolean(JarvisAccessibilityService.CONSENT_PREFERENCE_KEY, true).commit() }.getOrDefault(false)
                    if (saved) {
                        accessibilityConsentAccepted = true
                        showAccessibilityDisclosure = false
                        runCatching { context.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }.onFailure { error ->
                            gatewayTestStatus = "Could not open Android Accessibility settings: " + (error.message ?: "unknown error")
                        }
                    } else {
                        gatewayTestStatus = "Screen-access consent could not be saved. Accessibility remains blocked."
                    }
                }) { Text("Continue to Android settings") }
            },
            dismissButton = { TextButton(onClick = { showAccessibilityDisclosure = false }) { Text("Cancel") } }
        )
    }
    if (showNotificationDisclosure) {
        AlertDialog(
            onDismissRequest = { showNotificationDisclosure = false },
            title = { Text("Before enabling JARVIS notification access") },
            text = {
                Text("When enabled and after you consent, JARVIS reads notification app names, titles and preview text delivered by Android. It keeps up to 30 recent notifications in process memory only and displays a digest only when you directly ask it to check or read notifications. Notification turns are excluded from saved conversation history and AI prompt context. Spoken digests use an on-device speech voice only; notification text is never sent to the JARVIS AI gateway or cloud speech. You can withdraw consent in JARVIS or disable notification access at any time in Android Settings.")
            },
            confirmButton = {
                TextButton(onClick = {
                    val saved = JarvisNotificationListener.setDisclosureConsent(context, true)
                    if (saved) {
                        notificationConsentAccepted = true
                        notificationSystemAccessEnabled = JarvisNotificationListener.isNotificationAccessEnabled(context)
                        showNotificationDisclosure = false
                        runCatching { context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)) }.onFailure { error ->
                            gatewayTestStatus = "Could not open Android notification settings: " + (error.message ?: "unknown error")
                        }
                    } else {
                        gatewayTestStatus = "Notification-access consent could not be saved. Notification reading remains blocked."
                    }
                }) { Text("Continue to Android settings") }
            },
            dismissButton = { TextButton(onClick = { showNotificationDisclosure = false }) { Text("Cancel") } }
        )
    }

    if (showWebAgentDialog) {
        AlertDialog(
            onDismissRequest = { if (!isRunningWebAgent) showWebAgentDialog = false },
            title = { Text("Browser & Research") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text("Give JARVIS a public website and a research goal. Browser page reading is read-only. Website submission, sending, publishing, deleting, purchasing and account changes are blocked until action-specific approvals exist.")
                    OutlinedTextField(
                        value = webAgentUrl,
                        onValueChange = { webAgentUrl = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text("Starting website URL") },
                        placeholder = { Text("https://example.com") },
                        singleLine = true
                    )
                    OutlinedTextField(
                        value = webAgentGoal,
                        onValueChange = { webAgentGoal = it },
                        modifier = Modifier.fillMaxWidth(),
                        label = { Text("What should JARVIS research?") },
                        placeholder = { Text("Find the public pricing plans and summarize them. Do not purchase anything.") },
                        minLines = 3,
                        maxLines = 5
                    )
                    if (webAgentStatus.isNotBlank()) {
                        Text(webAgentStatus, color = Color(0xFFC0C0C0), style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = {
                Button(
                    enabled = !isRunningWebAgent && webAgentUrl.startsWith("http") && webAgentGoal.isNotBlank(),
                    onClick = {
                        isRunningWebAgent = true
                        webAgentStatus = "Connecting to browser research…"
                        scope.launch {
                            val result = withContext(Dispatchers.IO) {
                                runCatching {
                                    AiGatewayClient.runWebAgent(gatewayUrl, webAgentUrl, webAgentGoal)
                                }
                            }
                            isRunningWebAgent = false
                            result.fold(
                                onSuccess = { output ->
                                    showWebAgentDialog = false
                                    record("Browser research task: ${webAgentGoal.trim()}", output)
                                },
                                onFailure = { error ->
                                    webAgentStatus = "Task failed: ${error.message ?: "Unknown error"}"
                                }
                            )
                        }
                    }
                ) { Text(if (isRunningWebAgent) "Running…" else "Run task") }
            },
            dismissButton = {
                OutlinedButton(
                    enabled = !isRunningWebAgent,
                    onClick = { showWebAgentDialog = false }
                ) { Text("Cancel") }
            }
        )
    }

    pendingTapTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { pendingTapTarget = null },
            title = { Text("Approve screen interaction") },
            text = {
                Text("JARVIS will look for a visible control containing “$target” and tap it. Review the current screen first. Do not approve if this could send a message, publish content, delete data, make a purchase, or change security settings.")
            },
            confirmButton = {
                Button(onClick = {
                    pendingTapTarget = null
                    val success = JarvisAccessibilityService.tapText(target, JarvisAccessibilityExecutionOrigin.USER_DIRECTED_CHAT, userApproved = true)
                    record("tap $target", if (success) "Tapped the matching visible control." else "I couldn't find a matching clickable control. Check that Accessibility is enabled and the target is visible.")
                }) { Text("Approve this tap") }
            },
            dismissButton = {
                OutlinedButton(onClick = { pendingTapTarget = null; record("tap $target", "Denied. No screen interaction was performed.") }) { Text("Deny") }
            }
        )
    }

    pendingTaskApproval?.let { task ->
        AlertDialog(
            onDismissRequest = { pendingTaskApproval = null },
            title = { Text("JARVIS approval checkpoint") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text("Task: ${task.title}")
                    Text("This task looks consequential. Approving allows JARVIS to prepare research, a plan or a draft in the background only. It does not authorize sending, publishing, deleting, purchasing, calling, changing settings or modifying external data. Those actions need a separate connected tool and a fresh action-specific approval.")
                }
            },
            confirmButton = {
                Button(onClick = {
                    pendingTaskApproval = null
                    val approved = taskEngine.approveForExecution(task.id)
                    if (approved != null) JarvisTaskScheduler.enqueue(context, task.id)
                    agentTasks = taskEngine.load()
                }) { Text("Approve preparation once") }
            },
            dismissButton = {
                OutlinedButton(onClick = {
                    pendingTaskApproval = null
                    taskEngine.updateStatus(task.id, JarvisTaskStatus.PLANNED, "User declined the approval checkpoint.")
                    agentTasks = taskEngine.load()
                }) { Text("Deny") }
            }
        )
    }

    pendingOwnerApproval?.let { (toolName, actionInput) ->
        AlertDialog(
            onDismissRequest = { if (!isExecutingOwnerApproval) pendingOwnerApproval = null },
            title = { Text("Review exact JARVIS action") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text("Tool: $toolName", style = MaterialTheme.typography.titleMedium)
                    Text("Exact input:", style = MaterialTheme.typography.labelLarge)
                    Text(
                        JarvisOwnerApprovalCanonicalizer.canonical(
                            JarvisOwnerApprovalCanonicalizer.toPlainObject(actionInput)
                        ),
                        style = MaterialTheme.typography.bodySmall
                    )
                    Text("This signature expires in two minutes and authorizes this tool and input only. Android biometrics are required.")
                    if (isExecutingOwnerApproval) Text("Waiting for biometric confirmation or Worker verification…")
                }
            },
            confirmButton = {
                Button(
                    enabled = !isExecutingOwnerApproval,
                    onClick = {
                        val activity = context as? ComponentActivity
                        if (activity == null) {
                            pendingOwnerApproval = null
                            record("Owner approval for $toolName", "This Android screen cannot start biometric authentication. No action was sent.")
                        } else {
                            isExecutingOwnerApproval = true
                            AiGatewayClient.configure(context)
                            JarvisOwnerApprovalSigner().signToolActionWithBiometric(
                                activity = activity,
                                toolName = toolName,
                                input = actionInput,
                                onSigned = { signedEnvelope ->
                                    scope.launch {
                                        val result = withContext(Dispatchers.IO) {
                                            runCatching {
                                                AiGatewayClient.executeOwnerApprovedAction(gatewayUrl, signedEnvelope)
                                            }
                                        }
                                        isExecutingOwnerApproval = false
                                        pendingOwnerApproval = null
                                        record(
                                            "Owner-approved action: $toolName",
                                            result.fold(
                                                onSuccess = { response ->
                                                    "Worker confirmed the exact owner-approved action. Result: " +
                                                        (response.optJSONObject("result")?.toString() ?: "No result details returned.")
                                                },
                                                onFailure = { error ->
                                                    "Owner-approved action was not confirmed: ${error.message ?: "unknown error"}. Check the Worker result before retrying."
                                                }
                                            )
                                        )
                                    }
                                },
                                onError = { message ->
                                    isExecutingOwnerApproval = false
                                    pendingOwnerApproval = null
                                    record("Owner approval for $toolName", "$message No action was sent.")
                                }
                            )
                        }
                    }
                ) { Text(if (isExecutingOwnerApproval) "Authenticating…" else "Confirm & authenticate") }
            },
            dismissButton = {
                OutlinedButton(
                    enabled = !isExecutingOwnerApproval,
                    onClick = {
                        pendingOwnerApproval = null
                        record("Owner approval for $toolName", "Denied. No action was sent.")
                    }
                ) { Text("Deny") }
            }
        )
    }

    pendingAction?.let { action ->
        AlertDialog(
            onDismissRequest = { pendingAction = null },
            title = { Text("JARVIS needs your approval") },
            text = {
                Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    Text(action.title, style = MaterialTheme.typography.titleMedium)
                    Text(action.explanation)
                    Text("Command: ${action.requestedCommand}")
                    Text("This approval applies to this action only.")
                }
            },
            confirmButton = {
                Button(onClick = {
                    pendingAction = null
                    try {
                        context.startActivity(
                            action.intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        )
                        record(action.requestedCommand, "Approved. I opened the requested Android screen or app.")
                    } catch (_: Exception) {
                        record(action.requestedCommand, "Android could not open that action on this device.")
                    }
                }) { Text("Approve once") }
            },
            dismissButton = {
                OutlinedButton(onClick = {
                    pendingAction = null
                    record(action.requestedCommand, "Denied. I cancelled that action and did not run it.")
                }) { Text("Deny") }
            }
        )
    }
}

@Composable
private fun JarvisCore(isThinking: Boolean) {
    val transition = rememberInfiniteTransition(label = "jarvis-core")
    val pulse by transition.animateFloat(
        initialValue = 0.94f,
        targetValue = if (isThinking) 1.09f else 1.035f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = if (isThinking) 650 else 1800),
            repeatMode = RepeatMode.Reverse
        ),
        label = "core-pulse"
    )

    Column(
        modifier = Modifier.fillMaxWidth(),
        horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally,
        verticalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Box(
            modifier = Modifier
                .size(132.dp)
                .scale(pulse)
                .background(
                    Brush.radialGradient(
                        listOf(
                            Color(0x55C6C6C6),
                            Color(0x228D8D8D),
                            Color.Transparent
                        )
                    ),
                    CircleShape
                )
                .padding(8.dp)
                .background(
                    Brush.radialGradient(
                        listOf(Color(0xFF494949), Color(0xFF181818), Color(0xFF0F0F0F))
                    ),
                    CircleShape
                ),
            contentAlignment = androidx.compose.ui.Alignment.Center
        ) {
            Surface(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(5.dp),
                shape = CircleShape,
                color = Color.Transparent,
                border = androidx.compose.foundation.BorderStroke(
                    1.dp,
                    Brush.sweepGradient(
                        listOf(
                            Color(0xFFE1E1E1),
                            Color(0xFF6E6E6E),
                            Color(0xFFADADAD),
                            Color(0xFFE1E1E1)
                        )
                    )
                )
            ) {
                Box(contentAlignment = androidx.compose.ui.Alignment.Center) {
                    Surface(
                        modifier = Modifier.size(78.dp),
                        shape = CircleShape,
                        color = Color(0xFF282828),
                        border = androidx.compose.foundation.BorderStroke(1.dp, Color(0xFFCBCBCB))
                    ) {
                        Column(
                            modifier = Modifier.fillMaxSize(),
                            horizontalAlignment = androidx.compose.ui.Alignment.CenterHorizontally,
                            verticalArrangement = Arrangement.Center
                        ) {
                            Text(
                                "J",
                                color = Color(0xFFECECEC),
                                style = MaterialTheme.typography.headlineLarge
                            )
                            Text(
                                "CORE",
                                color = Color(0xFFCBCBCB),
                                style = MaterialTheme.typography.labelSmall
                            )
                        }
                    }
                }
            }
        }
        Text(
            if (isThinking) "PROCESSING REQUEST" else "NEURAL SYSTEM STANDBY",
            color = if (isThinking) Color(0xFFADADAD) else Color(0xFFB5B5B5),
            style = MaterialTheme.typography.labelSmall
        )
        Text(
            "SECURE  •  PERSONAL  •  INTELLIGENT",
            color = Color(0xFF7F7F7F),
            style = MaterialTheme.typography.labelSmall
        )
    }
}

/** Prepares an action only. It never launches an Intent. */
internal fun resolvePhoneAction(
    context: Context,
    rawCommand: String
): Pair<PendingPhoneAction?, String>? {
    val command = rawCommand.trim().lowercase(Locale.ROOT)
    val launchers = mapOf(
        "youtube" to "com.google.android.youtube",
        "whatsapp" to "com.whatsapp",
        "chrome" to "com.android.chrome",
        "google maps" to "com.google.android.apps.maps",
        "maps" to "com.google.android.apps.maps",
        "gmail" to "com.google.android.gm"
    )

    fun approval(title: String, explanation: String, intent: Intent) =
        PendingPhoneAction(title, explanation, rawCommand, intent) to ""

    fun installedApps(): List<JarvisLaunchableApp> {
        val launcherIntent = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        return context.packageManager.queryIntentActivities(launcherIntent, 0)
            .mapNotNull { info ->
                val appPackage = info.activityInfo?.packageName ?: return@mapNotNull null
                val label = runCatching { info.loadLabel(context.packageManager).toString() }
                    .getOrDefault(appPackage)
                JarvisLaunchableApp(appPackage, label)
            }
            .distinctBy { it.packageName }
    }

    if (command == "time" || command.contains("what time")) {
        return null to "It's ${SimpleDateFormat("h:mm a", Locale.getDefault()).format(Date())}."
    }
    if (command == "date" || command.contains("today's date") || command.contains("what is the date")) {
        return null to "Today is ${SimpleDateFormat("EEEE, d MMMM yyyy", Locale.getDefault()).format(Date())}."
    }
    if (command == "settings" || command == "open settings") {
        return approval("Open Android Settings", "JARVIS will open the system Settings screen.", Intent(Settings.ACTION_SETTINGS))
    }
    if (command.contains("wifi") || command.contains("wi-fi")) {
        return approval("Open Wi-Fi settings", "You remain in control of network changes.", Intent(Settings.ACTION_WIFI_SETTINGS))
    }
    if (command.contains("bluetooth")) {
        return approval("Open Bluetooth settings", "You remain in control of pairing and changes.", Intent(Settings.ACTION_BLUETOOTH_SETTINGS))
    }
    if (command == "camera" || command == "open camera") {
        return approval("Open camera", "JARVIS will open the camera. It will not take a photo automatically.", Intent(MediaStore.ACTION_IMAGE_CAPTURE))
    }
    if (command == "compose email" || command == "draft email") {
        return approval(
            "Open an email draft",
            "JARVIS will open your email composer. Review the recipient and content yourself; nothing is sent automatically.",
            Intent(Intent.ACTION_SENDTO, Uri.parse("mailto:"))
        )
    }
    if (command.startsWith("draft whatsapp ")) {
        val draft = rawCommand.substringAfter("draft whatsapp", "").trim()
        if (draft.isBlank()) return null to "Tell me what message to prepare after 'draft whatsapp'."
        if (context.packageManager.getLaunchIntentForPackage("com.whatsapp") == null) {
            return null to "WhatsApp is not available on this device."
        }
        val intent = Intent(Intent.ACTION_SEND).apply {
            type = "text/plain"
            setPackage("com.whatsapp")
            putExtra(Intent.EXTRA_TEXT, draft.take(4000))
        }
        return approval(
            "Prepare a WhatsApp message",
            "JARVIS will open a WhatsApp draft containing your text. You must review and press Send yourself.",
            intent
        )
    }
    if (command.startsWith("call ") && command.removePrefix("call ").matches(Regex("[+0-9() .-]{4,24}"))) {
        val number = rawCommand.substringAfter("call ").trim()
        return approval(
            "Open the phone dialer",
            "JARVIS will place the number in the dialer. It will not place the call.",
            Intent(Intent.ACTION_DIAL, Uri.parse("tel:" + Uri.encode(number)))
        )
    }
    if (command == "call" || command.contains("dialer")) {
        return approval("Open phone dialer", "JARVIS will open the dialer, not place a call.", Intent(Intent.ACTION_DIAL))
    }
    if (command.startsWith("set alarm") || command.startsWith("alarm")) {
        return approval("Open alarms", "Review and confirm the alarm in the Android alarm screen.", Intent(AlarmClock.ACTION_SHOW_ALARMS))
    }
    if (command == "list apps" || command.startsWith("search apps ") || command.startsWith("find app ")) {
        val query = when {
            command.startsWith("search apps ") -> rawCommand.drop("search apps ".length).trim()
            command.startsWith("find app ") -> rawCommand.drop("find app ".length).trim()
            else -> ""
        }
        if (query.length > 64) return null to "App search text is too long."
        val matches = if (query.isBlank()) {
            installedApps().sortedBy { it.label.lowercase(Locale.ROOT) }
        } else {
            JarvisInstalledAppMatcher.partialMatches(query, installedApps())
        }
        val labelCounts = matches.groupingBy {
            JarvisInstalledAppMatcher.normalize(it.label)
        }.eachCount()
        val visible = matches.take(40).map { app ->
            if ((labelCounts[JarvisInstalledAppMatcher.normalize(app.label)] ?: 0) > 1) {
                "${app.label} (${app.packageName})"
            } else {
                app.label
            }
        }.distinct()
        return null to when {
            visible.isEmpty() -> "I couldn't find any installed app matching '$query'."
            query.isBlank() -> "Launchable apps on this device: " + visible.joinToString(", ")
            else -> "Installed apps matching '$query': " + visible.joinToString(", ")
        }
    }
    if (command.startsWith("install app ") || command.startsWith("get app ")) {
        val query = command.removePrefix("install app ").removePrefix("get app ").trim()
        if (query.isBlank()) return null to "Tell me which app you want to find on Google Play."
        if (query.length > 80) return null to "App search text is too long."
        val storeSearch = Intent(
            Intent.ACTION_VIEW,
            Uri.parse("https://play.google.com/store/search?q=" + Uri.encode(query) + "&c=apps")
        )
        return approval(
            "Find $query on Google Play",
            "JARVIS will open the official Google Play search. Verify the app publisher and permissions, then confirm installation in Android. JARVIS will not sideload or install an app silently.",
            storeSearch
        )
    }
    if (command.startsWith("search ") || command.startsWith("google ")) {
        val query = rawCommand.substringAfter(' ').trim()
        return approval(
            "Search the web",
            "Open a browser search for: $query",
            Intent(Intent.ACTION_VIEW, Uri.parse("https://www.google.com/search?q=" + Uri.encode(query)))
        )
    }
    if (command.startsWith("navigate to ") || command.startsWith("map ")) {
        val destination = rawCommand.substringAfter(" to ", rawCommand.substringAfter("map ", "")).trim()
        return approval(
            "Open Maps",
            "Open Maps for: $destination",
            Intent(Intent.ACTION_VIEW, Uri.parse("geo:0,0?q=" + Uri.encode(destination)))
        )
    }
    if (command.startsWith("open ") || command.startsWith("launch ")) {
        val requested = command.removePrefix("open ").removePrefix("launch ")
            .removePrefix("app ").removeSuffix(" app").removePrefix("the ").trim()
        if (requested.isBlank()) return null to "Tell me which installed app you want to open."
        val launchableApps = installedApps()
        val knownPackage = launchers[requested]
        val knownIntent = knownPackage?.let(context.packageManager::getLaunchIntentForPackage)
        val packageName = if (knownIntent != null) {
            requireNotNull(knownPackage)
        } else {
            val matches = JarvisInstalledAppMatcher.exactMatches(requested, launchableApps)
            if (matches.size > 1) {
                val choices = matches.map { "${it.label} (${it.packageName})" }.joinToString(", ")
                return null to "I found more than one app matching '$requested' ($choices). Tell me the exact app name so I don't open the wrong one."
            }
            matches.singleOrNull()?.packageName
                ?: return null to "I couldn't find an installed app named '$requested'. Try its exact name from your app drawer."
        }
        val launcherActivity = context.packageManager.queryIntentActivities(
            Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER).setPackage(packageName),
            0
        ).firstOrNull { it.activityInfo?.packageName == packageName }?.activityInfo
            ?: return null to "Android could not launch '$requested' on this device."
        // Build an explicit component; never leave app launch to an implicit resolver.
        val appIntent = Intent(Intent.ACTION_MAIN)
            .addCategory(Intent.CATEGORY_LAUNCHER)
            .setComponent(android.content.ComponentName(packageName, launcherActivity.name))
            .setPackage(packageName)
        val appLabel = launchableApps.firstOrNull { it.packageName == packageName }?.label ?: requested
        return approval(
            "Open $appLabel",
            "JARVIS will launch $appLabel. It will not read or change the app's data.",
            appIntent
        )
    }
    return null
}
