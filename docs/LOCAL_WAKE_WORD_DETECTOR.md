# Local wake-word detector

## Implementation

JARVIS now has an isolated on-device keyword-spotting engine based on sherpa-onnx's English Zipformer KWS model. It captures mono 16 kHz PCM through Android AudioRecord and decodes the single configured phrase, `JARVIS`, locally. It does not send wake audio to the AI gateway and does not fall back to Android SpeechRecognizer or cloud transcription.

The detector is deliberately not self-starting. The caller must first obtain explicit user consent, confirm RECORD_AUDIO permission, and run inside a user-visible microphone foreground service with a Stop action. The service integration is a separate step; do not expose an always-listening toggle until that integration and lifecycle tests are complete.

## Model installation

Use the official English model archive:

`https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01.tar.bz2`

Extract it into the app-private directory `files/wakeword-model/`. The detector requires these files:

- `encoder-epoch-12-avg-2-chunk-16-left-64.int8.onnx`
- `decoder-epoch-12-avg-2-chunk-16-left-64.onnx`
- `joiner-epoch-12-avg-2-chunk-16-left-64.int8.onnx`
- `tokens.txt`
- `bpe.model`
- `keywords.txt`

The selected English model is documented by sherpa-onnx as a 3.3M-parameter KWS model. Model and runtime licenses must be reviewed before distribution. Do not check model binaries into this repository.

## Current boundary

This commit adds the local detector engine and model-layout validation. It does not yet connect the detector to `JarvisVoiceSessionService`, provide an in-app model installer, or prove wake detection accuracy/power use on the Redmi Note 13 4G. The feature must remain unavailable in the UI until those follow-up steps pass CI and physical-device validation.
