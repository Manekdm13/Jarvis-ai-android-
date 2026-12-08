package com.manekdm13.jarvis

import android.annotation.SuppressLint
import android.content.Context
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Handler
import android.os.Looper
import com.k2fsa.sherpa.onnx.FeatureConfig
import com.k2fsa.sherpa.onnx.KeywordSpotter
import com.k2fsa.sherpa.onnx.KeywordSpotterConfig
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import java.io.File
import java.util.concurrent.atomic.AtomicBoolean

/**
 * Explicitly opt-in, on-device keyword spotter.
 *
 * The caller must own a visible microphone foreground service and pass a model
 * directory installed from the official sherpa-onnx KWS model archive. This
 * class never falls back to Android/cloud speech recognition.
 */
internal class LocalWakeWordDetector(
    private val context: Context,
    private val modelDirectory: File,
    private val onWakePhrase: () -> Unit,
    private val onFailure: (String) -> Unit
) {
    private val mainHandler = Handler(Looper.getMainLooper())
    private val running = AtomicBoolean(false)
    @Volatile private var recorder: AudioRecord? = null
    @Volatile private var worker: Thread? = null
    @Volatile private var spotter: KeywordSpotter? = null
    @Volatile private var stream: com.k2fsa.sherpa.onnx.OnlineStream? = null

    @SuppressLint("MissingPermission")
    fun start(): Boolean {
        if (!running.compareAndSet(false, true)) return true
        if (context.checkSelfPermission(android.Manifest.permission.RECORD_AUDIO) !=
            android.content.pm.PackageManager.PERMISSION_GRANTED
        ) {
            running.set(false)
            onFailureOnMain("Microphone permission is required.")
            return false
        }

        val files = WakeWordModelLayout(modelDirectory)
        val missing = files.missingFiles()
        if (missing.isNotEmpty()) {
            running.set(false)
            onFailureOnMain("The offline wake-word model is not installed. Missing: ${missing.joinToString()}")
            return false
        }

        try {
            val model = files
            val config = KeywordSpotterConfig(
                featConfig = FeatureConfig(sampleRate = SAMPLE_RATE, featureDim = 80),
                modelConfig = OnlineModelConfig(
                    transducer = OnlineTransducerModelConfig(
                        encoder = model.encoder.absolutePath,
                        decoder = model.decoder.absolutePath,
                        joiner = model.joiner.absolutePath
                    ),
                    tokens = model.tokens.absolutePath,
                    numThreads = 1,
                    provider = "cpu",
                    modelType = "zipformer2",
                    modelingUnit = "bpe",
                    bpeVocab = model.bpeModel.absolutePath
                ),
                keywordsFile = model.keywords.absolutePath,
                keywordsScore = 1.5f,
                keywordsThreshold = 0.35f,
                numTrailingBlanks = 2
            )
            val localSpotter = KeywordSpotter(config = config)
            synchronized(resourceLock) { spotter = localSpotter }
            val localStream = localSpotter.createStream(WAKE_PHRASE)
            synchronized(resourceLock) { stream = localStream }
            val minBytes = AudioRecord.getMinBufferSize(
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            )
            if (minBytes <= 0) error("Android could not determine microphone buffer size ($minBytes).")
            val localRecorder = AudioRecord(
                MediaRecorder.AudioSource.VOICE_RECOGNITION,
                SAMPLE_RATE,
                AudioFormat.CHANNEL_IN_MONO,
                AudioFormat.ENCODING_PCM_16BIT,
                maxOf(minBytes * 2, SAMPLE_RATE * 2 / 5)
            )
            synchronized(resourceLock) { recorder = localRecorder }
            if (localRecorder.state != AudioRecord.STATE_INITIALIZED) {
                error("Android could not initialize the wake-word microphone.")
            }
            synchronized(resourceLock) {
                worker = Thread(
                    { readAudioLoop(localRecorder, localSpotter, localStream) },
                    "JarvisLocalWakeWord"
                ).apply { isDaemon = true }
            }
            localRecorder.startRecording()
            if (localRecorder.recordingState != AudioRecord.RECORDSTATE_RECORDING) {
                error("Android did not start microphone capture.")
            }
            synchronized(resourceLock) { worker }?.start()
            return true
        } catch (error: Exception) {
            running.set(false)
            releaseResources()
            onFailureOnMain(error.message ?: "Could not initialize the offline wake-word detector.")
            return false
        }
    }

    private fun readAudioLoop(
        audioRecord: AudioRecord,
        keywordSpotter: KeywordSpotter,
        onlineStream: com.k2fsa.sherpa.onnx.OnlineStream
    ) {
        val pcm = ShortArray(SAMPLES_PER_READ)
        var wakeDetected = false
        try {
            while (running.get()) {
                val count = audioRecord.read(pcm, 0, pcm.size, AudioRecord.READ_BLOCKING)
                if (count == AudioRecord.ERROR_DEAD_OBJECT) error("Microphone was disconnected.")
                if (count <= 0) {
                    if (count == AudioRecord.ERROR_INVALID_OPERATION) error("Microphone capture is unavailable.")
                    continue
                }
                val samples = FloatArray(count) { index -> pcm[index] / 32768.0f }
                onlineStream.acceptWaveform(samples, sampleRate = SAMPLE_RATE)
                while (running.get() && keywordSpotter.isReady(onlineStream)) {
                    keywordSpotter.decode(onlineStream)
                    val detected = keywordSpotter.getResult(onlineStream).keyword
                        .trim()
                        .replace('_', ' ')
                    if (detected.equals(WAKE_PHRASE, ignoreCase = true)) {
                        if (running.compareAndSet(true, false)) wakeDetected = true
                        break
                    }
                }
            }
        } catch (error: Exception) {
            if (running.compareAndSet(true, false)) {
                onFailureOnMain(error.message ?: "Offline wake-word detection stopped unexpectedly.")
            }
        } finally {
            // Release AudioRecord before handing the microphone to SpeechRecognizer.
            releaseResources()
            if (wakeDetected) mainHandler.post(onWakePhrase)
        }
    }

    fun stop() {
        running.set(false)
        val (activeRecorder, activeWorker) = synchronized(resourceLock) {
            recorder to worker
        }
        // AudioRecord.stop() unblocks a blocking read. The capture thread remains
        // the sole owner responsible for releasing native handles in its finally.
        runCatching { activeRecorder?.stop() }
        activeWorker?.interrupt()
        if (activeWorker == null) {
            releaseResources()
        } else if (Thread.currentThread() !== activeWorker) {
            runCatching { activeWorker.join(STOP_JOIN_MS) }
            // If join times out, do not free native objects under a live read().
            // The worker's finally block will release them when it exits.
        }
    }

    /**
     * stop() and the capture thread's finally block can race. Detach native
     * handles exactly once under the monitor, then release the detached handles.
     */
    private fun releaseResources() {
        val resources = synchronized(resourceLock) {
            val detached = Triple(recorder, stream, spotter)
            recorder = null
            stream = null
            spotter = null
            worker = null
            detached
        }
        runCatching { resources.first?.stop() }
        runCatching { resources.first?.release() }
        runCatching { resources.second?.release() }
        runCatching { resources.third?.release() }
    }

    private fun onFailureOnMain(message: String) {
        mainHandler.post { onFailure(message) }
    }

    private val resourceLock = Any()

    companion object {
        const val WAKE_PHRASE = "JARVIS"
        private const val SAMPLE_RATE = 16_000
        private const val SAMPLES_PER_READ = 1_600
        private const val STOP_JOIN_MS = 700L
    }
}

/** Files from the official sherpa-onnx English Zipformer KWS model archive. */
internal class WakeWordModelLayout(private val directory: File) {
    val encoder = File(directory, "encoder-epoch-12-avg-2-chunk-16-left-64.onnx")
    val decoder = File(directory, "decoder-epoch-12-avg-2-chunk-16-left-64.onnx")
    val joiner = File(directory, "joiner-epoch-12-avg-2-chunk-16-left-64.onnx")
    val tokens = File(directory, "tokens.txt")
    val bpeModel = File(directory, "bpe.model")
    val keywords = File(directory, "keywords.txt")

    fun missingFiles(): List<String> = listOf(encoder, decoder, joiner, tokens, bpeModel, keywords)
        .filterNot { it.isFile && it.length() > 0L }
        .map { it.name }
}
