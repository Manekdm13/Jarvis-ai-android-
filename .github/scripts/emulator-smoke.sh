#!/usr/bin/env bash
set -euo pipefail
set -x

mkdir -p artifacts/emulator

wait_for_android_boot() {
  # ADB may report the emulator as offline immediately after instrumentation
  # reconnects. Reconnect the transport while polling rather than waiting on
  # adb wait-for-device, which can otherwise stall without repairing it.
  for attempt in $(seq 1 60); do
    adb start-server >/dev/null 2>&1 || true
    adb reconnect offline >/dev/null 2>&1 || true
    state="$(adb devices | awk '$1 == "emulator-5554" { print $2 }')"
    if [ "$state" = "device" ]; then
      booted="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
      if [ "$booted" = "1" ]; then
        return 0
      fi
    fi
    sleep 5
  done
  adb devices -l >&2 || true
  echo "Emulator did not return online and finish booting after ADB reconnect attempts." >&2
  return 1
}

wait_for_android_boot
adb devices -l
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info
# Instrumentation can briefly reset the ADB transport; wait for online state
# before starting the separate host-orchestrated recovery harness.
wait_for_android_boot

# Gradle's connected test task uninstalls both APKs when its run finishes.
# Reinstall them before the host starts a fresh instrumentation session.
APP_APK="app/build/outputs/apk/debug/app-debug.apk"
TEST_APK="app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk"
test -s "$APP_APK"
test -s "$TEST_APK"
adb install -r "$APP_APK" | tee artifacts/emulator/harness-app-install.txt
adb install -r "$TEST_APK" | tee artifacts/emulator/harness-test-install.txt

# Exercise the actual native LiteRT runtime in CI, not a skip-only placeholder.
# Download the pinned model on the host, verify its published SHA-256, then
# stream it into the debug app's private files directory before forcing the test.
MODEL_URL="https://huggingface.co/litert-community/Qwen3-0.6B/resolve/8d42ab5f1db14cad987fac57aeb17d070f9e180d/Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
MODEL_SHA256="bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0"
MODEL_FILE="artifacts/emulator/Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
DEVICE_STAGING_FILE="/data/local/tmp/jarvis-qwen3-0.6b_dynamic_wi4b32_afp32.litertlm"
# Always remove the large host download, including when a transfer or test fails.
cleanup_model_transfer() {
  rm -f "$MODEL_FILE"
  adb shell rm -f "$DEVICE_STAGING_FILE" /data/local/tmp/jarvis-qwen3-0.6b.sha256 >/dev/null 2>&1 || true
}
trap cleanup_model_transfer EXIT
mkdir -p "$(dirname "$MODEL_FILE")"
echo "Downloading pinned Qwen3 0.6B LiteRT model for required offline inference acceptance..."
curl --fail --location --retry 4 --retry-all-errors --connect-timeout 30 --max-time 900 \
  --user-agent "JARVIS-Android-CI/3.0" "$MODEL_URL" --output "$MODEL_FILE"
echo "$MODEL_SHA256  $MODEL_FILE" | sha256sum --check -
MODEL_BYTES="$(stat -c '%s' "$MODEL_FILE")"
test "$MODEL_BYTES" -ge 314572800 && test "$MODEL_BYTES" -le 419430400
# run-as executes relative to the app's private data directory. Keep every
# destination relative: adb exec-in + an absolute /data/user/... path can make
# the device shell attempt to open the protected path outside the run-as context.
MODEL_RELATIVE_DIR="files/ai-models/qwen3-0.6b"
MODEL_RELATIVE_PATH="$MODEL_RELATIVE_DIR/Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
adb shell run-as com.manekdm13.jarvis mkdir -p "$MODEL_RELATIVE_DIR"
adb shell run-as com.manekdm13.jarvis test -d "$MODEL_RELATIVE_DIR"
# Use adb push for the host-to-device transfer. The 328 MiB INT4 model
# stdin payload through adb exec-in can be truncated by the emulator transport.
# Stage in Android's shared temp directory, then copy as the app UID into its
# private files directory; the model is never made world-readable in app storage.
adb push "$MODEL_FILE" "$DEVICE_STAGING_FILE" | tee artifacts/emulator/model-device-push.txt
adb shell test -s "$DEVICE_STAGING_FILE"
adb shell run-as com.manekdm13.jarvis cp "$DEVICE_STAGING_FILE" "$MODEL_RELATIVE_PATH"
adb shell run-as com.manekdm13.jarvis chmod 600 "$MODEL_RELATIVE_PATH"
adb shell run-as com.manekdm13.jarvis test -s "$MODEL_RELATIVE_PATH"
INSTALLED_MODEL_BYTES="$(adb shell run-as com.manekdm13.jarvis wc -c "$MODEL_RELATIVE_PATH" | awk '{print $1}' | tr -d '\r ')"
test "$INSTALLED_MODEL_BYTES" = "$MODEL_BYTES"
INSTALLED_MODEL_SHA256="$(adb shell run-as com.manekdm13.jarvis sha256sum "$MODEL_RELATIVE_PATH" | awk '{print $1}')"
test "$INSTALLED_MODEL_SHA256" = "$MODEL_SHA256"
# The EXIT trap removes the host download and temporary device staging copy;
# retain only the small checksum marker in diagnostics.
printf '%s\n' "$MODEL_SHA256" > artifacts/emulator/model.sha256
# Stage the tiny checksum marker like the model itself, then copy it into
# app-private storage as the app UID. Avoid adb exec-in/run-as stdin handling,
# which failed to create the marker on the emulator runner.
MARKER_STAGING_FILE="/data/local/tmp/jarvis-qwen3-0.6b.sha256"
adb push artifacts/emulator/model.sha256 "$MARKER_STAGING_FILE" | tee artifacts/emulator/model-marker-push.txt
adb shell test -s "$MARKER_STAGING_FILE"
adb shell run-as com.manekdm13.jarvis cp "$MARKER_STAGING_FILE" "$MODEL_RELATIVE_PATH.sha256"
adb shell run-as com.manekdm13.jarvis chmod 600 "$MODEL_RELATIVE_PATH.sha256"
adb shell run-as com.manekdm13.jarvis test -s "$MODEL_RELATIVE_PATH.sha256"
INSTALLED_MODEL_MARKER="$(adb shell run-as com.manekdm13.jarvis cat "$MODEL_RELATIVE_PATH.sha256" | tr -d '\r\n')"
test "$INSTALLED_MODEL_MARKER" = "$MODEL_SHA256"
adb shell rm -f "$MARKER_STAGING_FILE"

# Require the real model-backed native acceptance tests to execute (not skip):
# baseline inference, repeated engine unload/reload cycles, and a ten-turn soak.
run_offline_acceptance_test() {
  local method="$1"
  local output="$2"
  local metrics_output="${output%.txt}-metrics.txt"
  local result
  local status=0
  local expected_metric_count
  local actual_metric_count

  # Isolate each run so the uploaded metrics belong to this exact test.
  adb logcat -c
  result="$(adb shell am instrument -w \
    -e jarvis.requireOfflineModel true \
    -e class "com.manekdm13.jarvis.LiteRtOfflineInferenceInstrumentedTest#$method" \
    com.manekdm13.jarvis.test/androidx.test.runner.AndroidJUnitRunner 2>&1)" || status=$?
  printf '%s\n' "$result" | tee "$output"
  if [ "$status" -ne 0 ] || ! printf '%s' "$result" | grep -q 'OK (1 test)'; then
    echo "Required model-backed LiteRT acceptance test failed: $method" >&2
    return 1
  fi

  # The instrumentation tests emit latency and PSS values through this tag.
  # Preserve them in the Actions artifact instead of leaving them only in logcat.
  adb logcat -d -v threadtime -s JARVIS_OFFLINE_ACCEPTANCE:I '*:S' | tee "$metrics_output"
  case "$method" in
    verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded)
      expected_metric_count=3
      actual_metric_count="$(grep -c 'turn=[0-9].*elapsedMs=' "$metrics_output" || true)"
      ;;
    repeatedEngineUnloadReloadCyclesRemainUsable)
      expected_metric_count=6
      actual_metric_count="$(grep -c 'reloadCycle=[0-9].*elapsedMs=' "$metrics_output" || true)"
      ;;
    sustainedOfflineInferenceRemainsResponsiveAcrossTenTurns)
      expected_metric_count=10
      actual_metric_count="$(grep -c 'soakTurn=[0-9].*elapsedMs=.*totalPssKb=.*peakPssKb=' "$metrics_output" || true)"
      if ! grep -q 'soakComplete turns=10, peakPssKb=' "$metrics_output"; then
        echo "Ten-turn soak completion/memory summary was not captured." >&2
        return 1
      fi
      ;;
    *)
      echo "No metrics validation is defined for acceptance test: $method" >&2
      return 1
      ;;
  esac

  if [ "$actual_metric_count" -ne "$expected_metric_count" ]; then
    echo "Expected $expected_metric_count metric records for $method, captured $actual_metric_count." >&2
    return 1
  fi
  echo "Captured $actual_metric_count/$expected_metric_count runtime metric records for $method."
}

run_offline_acceptance_test verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded artifacts/emulator/offline-inference-required.txt
run_offline_acceptance_test repeatedEngineUnloadReloadCyclesRemainUsable artifacts/emulator/offline-reload-cycles-required.txt
run_offline_acceptance_test sustainedOfflineInferenceRemainsResponsiveAcrossTenTurns artifacts/emulator/offline-ten-turn-soak-required.txt

# Run destructive process-death steps from the CI host, not from the
# instrumentation process that the test intentionally terminates.
run_harness() {
  local phase="$1"
  local method="$2"
  local output="$3"
  local result
  local status=0
  wait_for_android_boot
  result="$(adb shell am instrument -w -e jarvisRecoveryPhase "$phase" -e class "com.manekdm13.jarvis.JarvisProcessDeathHarnessTest#$method" com.manekdm13.jarvis.test/androidx.test.runner.AndroidJUnitRunner 2>&1)" || status=$?
  printf '%s\n' "$result" | tee "$output"
  if [ "$status" -ne 0 ]; then
    echo "Instrumentation harness failed with exit code $status (phase=$phase, method=$method)." >&2
    return "$status"
  fi
  printf '%s' "$result" | grep -q "OK (1 test)"
}

run_harness prepare prepareCheckpoint artifacts/emulator/process-death-prepare.txt
adb shell am force-stop com.manekdm13.jarvis
adb shell am start -n com.manekdm13.jarvis/.MainActivity | tee artifacts/emulator/process-death-relaunch.txt
sleep 3
run_harness verify verifyAfterRestart artifacts/emulator/process-death-verify.txt

# Verify WorkManager and the encrypted task ledger survive a full emulator reboot,
# not just a force-stop/relaunch of the app process.
run_harness prepare prepareCheckpoint artifacts/emulator/reboot-prepare.txt
adb reboot
wait_for_android_boot
# The reboot itself does not guarantee Android will reopen the app. Explicitly
# launch MainActivity so its production startup recovery hook runs before verify.
adb shell am start -n com.manekdm13.jarvis/.MainActivity | tee artifacts/emulator/reboot-relaunch.txt
sleep 3
run_harness verify verifyAfterRestart artifacts/emulator/reboot-verify.txt
