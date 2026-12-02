#!/usr/bin/env bash
set -euo pipefail

mkdir -p artifacts/emulator
timeout 120s adb wait-for-device

for attempt in $(seq 1 60); do
  booted="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
  if [ "$booted" = "1" ]; then
    break
  fi
  sleep 5
done

test "$(adb shell getprop sys.boot_completed | tr -d '\r')" = "1"
adb devices -l
gradle connectedDebugAndroidTest --no-daemon --stacktrace --info

# Run destructive process-death steps from the CI host, not from the
# instrumentation process that the test intentionally terminates.
run_harness() {
  local phase="$1"
  local method="$2"
  local output="$3"
  local result
  result="$(adb shell am instrument -w -e jarvisRecoveryPhase "$phase" -e class "com.manekdm13.jarvis.JarvisProcessDeathHarnessTest#$method" com.manekdm13.jarvis.test/androidx.test.runner.AndroidJUnitRunner 2>&1)"
  printf '%s\n' "$result" | tee "$output"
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
timeout 180s adb wait-for-device
for attempt in $(seq 1 60); do
  booted="$(adb shell getprop sys.boot_completed 2>/dev/null | tr -d '\r' || true)"
  if [ "$booted" = "1" ]; then
    break
  fi
  sleep 5
done
test "$(adb shell getprop sys.boot_completed | tr -d '\r')" = "1"
run_harness verify verifyAfterRestart artifacts/emulator/reboot-verify.txt
