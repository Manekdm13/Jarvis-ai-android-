#!/usr/bin/env bash
set -euo pipefail

mkdir -p artifacts/emulator
wait_for_boot() {
  timeout 120s adb wait-for-device
  for attempt in $(seq 1 60); do
    booted="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
    if [ "$booted" = "1" ]; then return 0; fi
    sleep 5
  done
  adb devices -l >&2 || true
  echo "Android emulator did not finish booting." >&2
  return 1
}

wait_for_boot
adb devices -l
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info -Pandroid.testInstrumentationRunnerArguments.notClass=com.manekdm13.jarvis.JarvisWorkManagerRebootTest

adb shell settings put global airplane_mode_on 1
adb shell am broadcast -a android.intent.action.AIRPLANE_MODE --ez state true
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info -Pandroid.testInstrumentationRunnerArguments.class=com.manekdm13.jarvis.JarvisWorkManagerRebootTest#enqueueRecoveryTaskBeforeDeviceRestart

adb reboot
wait_for_boot
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info -Pandroid.testInstrumentationRunnerArguments.class=com.manekdm13.jarvis.JarvisWorkManagerRebootTest#verifyRecoveryAfterDeviceRestartAndResumeWhenNetworkReturns
