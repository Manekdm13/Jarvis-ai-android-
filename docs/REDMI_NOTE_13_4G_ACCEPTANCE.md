# Redmi Note 13 4G — JARVIS voice acceptance

This is the physical-device gate. CI/emulator success does **not** mark these checks complete.
Target device: Redmi Note 13 4G, Android/HyperOS build recorded at test time.

## Evidence to record

- JARVIS commit SHA and APK version/build number.
- Android version, HyperOS version, available storage, battery saver state.
- Each scenario: PASS / FAIL / BLOCKED, short observation, and relevant logcat excerpt.
- Do not record private conversation content in shared logs.

## Test scenarios

| ID | Scenario | Pass condition |
|---|---|---|
| V01 | First-run microphone permission denied | Call does not start; JARVIS explains the missing permission; no microphone foreground notification remains. |
| V02 | Grant microphone permission and start call from visible JARVIS screen | One ongoing “JARVIS voice call is active” notification appears with a working Stop call action. |
| V03 | Speak three English requests | Each request is transcribed once, answered in the same conversation, and the next listening turn becomes available. |
| V04 | Speak three Urdu requests | Urdu script is preserved, each request is handled once, and no empty/garbled transcript is silently accepted. |
| V05 | Interrupt JARVIS while TTS is speaking | Playback stops promptly, the interruption is handled as a new user turn, and the call session remains active. |
| V06 | Let JARVIS speak without talking | Its own speech is not repeatedly submitted as user input. |
| V07 | Switch to another app and lock the screen after explicitly starting the call | The user-visible microphone session continues where HyperOS permits; notification remains visible and Stop works. Record any OEM restriction rather than bypassing it. |
| V08 | Receive another audio-focus interruption (e.g. ordinary phone call) | JARVIS pauses/stops safely, reports the interruption, and does not leave a phantom active state. |
| V09 | Stop from the notification, then reopen JARVIS | Microphone capture ends; reopening does not silently restart it. |
| V10 | Run a background task while voice call is active | The voice loop remains responsive; task start/completion returns to the same conversation after UI reattachment. |
| V11 | Disable network briefly, then restore it | JARVIS reports network state honestly, does not duplicate the user turn, and recovers or offers a clear retry. |
| V12 | Force-stop the app / reboot the phone | No hidden microphone restart occurs. Durable tasks recover only according to their WorkManager policy after the user opens JARVIS again. |

## Suggested capture commands

Run from a computer with the Redmi connected and USB debugging explicitly enabled:

```bash
adb devices -l
adb shell getprop ro.product.model
adb shell getprop ro.build.version.release
adb shell getprop ro.build.version.sdk
adb logcat -c
# Perform one scenario, then:
adb logcat -d -v threadtime | grep -E 'JarvisVoiceSessionService|SpeechRecognizer|AndroidRuntime|JARVIS'
```

Keep the original unfiltered log private; redact account identifiers and any transcript text before sharing.

## Release gate

- All CI build, unit, instrumentation, emulator process-death, and gateway checks pass.
- The foreground-service integration test passes on the emulator.
- V01–V12 are recorded on the physical Redmi Note 13 4G; any blocked item is explicitly documented.
- No release claim is made for true continuous full-duplex streaming, hardware echo cancellation, wake-word operation, or background AI replies while the Activity is detached until those capabilities are separately implemented and measured.
