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

run_instrumentation() {
  local test_method="$1"
  local output_file="$2"
  local output
  output="$(adb shell am instrument -w -e class "com.manekdm13.jarvis.JarvisWorkManagerRebootTest#${test_method}" com.manekdm13.jarvis.test/androidx.test.runner.AndroidJUnitRunner 2>&1)" || {
    printf '%s\n' "$output" | tee "$output_file"
    return 1
  }
  printf '%s\n' "$output" | tee "$output_file"
  if ! grep -q "OK (1 test)" "$output_file" || grep -q "FAILURES!!!" "$output_file"; then
    echo "Instrumentation test ${test_method} did not report a clean pass." >&2
    return 1
  fi
}

wait_for_boot
adb devices -l

# Run the normal instrumentation suite first, excluding the two-phase reboot
# test. Gradle's test installer uninstalls the app after each invocation, so
# the reboot scenario below is installed and launched manually to preserve the
# app's private ledger and WorkManager database across both test phases.
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info -Pandroid.testInstrumentationRunnerArguments.notClass=com.manekdm13.jarvis.JarvisWorkManagerRebootTest
gradle assembleDebug assembleDebugAndroidTest --no-daemon --stacktrace --info

adb install -r app/build/outputs/apk/debug/app-debug.apk
adb install -r app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk

# Use ConnectivityService's supported shell command. Sending the protected
# AIRPLANE_MODE broadcast directly is rejected on Android 14.
adb shell cmd connectivity airplane-mode enable
run_instrumentation enqueueRecoveryTaskBeforeDeviceRestart artifacts/emulator/reboot-enqueue-instrumentation.txt

adb reboot
wait_for_boot
adb shell cmd connectivity airplane-mode disable
run_instrumentation verifyRecoveryAfterDeviceRestartAndResumeWhenNetworkReturns artifacts/emulator/reboot-recovery-instrumentation.txt
