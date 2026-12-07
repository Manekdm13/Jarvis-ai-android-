# Local wake-word mode

## What is implemented

JARVIS has an on-device sherpa-onnx English Zipformer keyword spotter for the phrase `JARVIS`. It reads mono 16 kHz PCM from Android `AudioRecord`; wake audio is processed locally and is not sent to the AI gateway.

The voice foreground service can now run an explicit wake-word session. When the phrase is detected, the detector releases `AudioRecord` before Android `SpeechRecognizer` takes the microphone. A captured command is persisted to the encrypted voice inbox. In wake-word mode the service waits for the assistant's audio playback to finish before restarting local keyword spotting, so the detector and recognizer never intentionally capture at the same time.

The user starts the mode from Settings after installing the model and granting microphone permission. The ongoing microphone foreground-service notification exposes a Stop action. The service does not start automatically at boot or while JARVIS is not in an explicitly started session.

## Model download and integrity

The Settings action downloads the official English archive directly from sherpa-onnx over HTTPS. The archive is not bundled in the APK or committed to this repository.

- Archive: `sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2`
- Expected size: `17,626,723` bytes
- SHA-256: `f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a`
- Source: https://github.com/k2-fsa/sherpa-onnx/releases/tag/kws-models

The installer verifies the pinned SHA-256 before extraction, accepts only the expected archive root and required regular files, enforces per-file size limits, rejects links/special files and path traversal, stages the extracted files in app-private storage, and swaps the model directory only after validation.

Required files in `files/wakeword-model/`:

- `encoder-epoch-12-avg-2-chunk-16-left-64.onnx`
- `decoder-epoch-12-avg-2-chunk-16-left-64.onnx`
- `joiner-epoch-12-avg-2-chunk-16-left-64.onnx`
- `tokens.txt`
- `bpe.model`
- `keywords.txt`

## Important limitations

- This keyword-spotting model supports English only. It does not establish Urdu wake-word accuracy. Urdu command recognition after wake depends on the Android speech-recognition service and selected language; `EXTRA_PREFER_OFFLINE` is a preference, not a guarantee that every device's recognizer stays offline.
- The wake detector has not yet been accuracy-, thermal-, or battery-tested on the Redmi Note 13 4G / HyperOS.
- The model archive itself has no separate model-specific license notice in the release. Do not redistribute or bundle the weights until upstream licensing for this exact artifact is clear. The app downloads the archive directly for the user's own installation.
- CI must verify the JitPack runtime and Android ABI packaging before this feature is considered build-verified.
