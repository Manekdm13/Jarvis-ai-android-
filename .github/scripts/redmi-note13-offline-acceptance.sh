#!/usr/bin/env bash
set -euo pipefail

# Physical-device acceptance harness for the Redmi Note 13 4G.
# Prerequisites:
#   - USB debugging enabled and exactly one adb device connected
#   - JARVIS debug APK + androidTest APK installed from the same commit
#   - Verified INT4 model and its .sha256 marker already in app-private storage
# Run from repository root: bash .github/scripts/redmi-note13-offline-acceptance.sh

PACKAGE="com.manekdm13.jarvis"
RUNNER="${PACKAGE}.test/androidx.test.runner.AndroidJUnitRunner"
MODEL="files/ai-models/qwen3-0.6b/Qwen3-0.6B_dynamic_wi4b32_afp32.litertlm"
EXPECTED_MODEL_SHA="bf1aba9ce8d963124407353c6aa4cbf72eba78db21ae133de983eac672ce83e0"
OUT="artifacts/redmi-note13"
mkdir -p "$OUT"

command -v adb >/dev/null || { echo "adb is required." >&2; exit 2; }
DEVICE_COUNT="$(adb devices | awk 'NR>1 && $2=="device" {n++} END {print n+0}')"
test "$DEVICE_COUNT" -eq 1 || { echo "Connect exactly one authorized adb device (found $DEVICE_COUNT)." >&2; exit 2; }

DEVICE_MODEL="$(adb shell getprop ro.product.model | tr -d '\r')"
DEVICE_NAME="$(adb shell getprop ro.product.marketname | tr -d '\r')"
DEVICE_DEVICE="$(adb shell getprop ro.product.device | tr -d '\r')"
if [[ "$DEVICE_MODEL $DEVICE_NAME $DEVICE_DEVICE" != *"23129RAA4G"* && "$DEVICE_MODEL $DEVICE_NAME $DEVICE_DEVICE" != *"Redmi Note 13"* && "$DEVICE_DEVICE" != "sapphiren" ]]; then
  echo "Refusing to label this run as Redmi Note 13 4G: model=$DEVICE_MODEL market=$DEVICE_NAME device=$DEVICE_DEVICE" >&2
  exit 3
fi

{
  echo "timestamp=$(date -Is)"
  echo "model=$DEVICE_MODEL"
  echo "market_name=$DEVICE_NAME"
  echo "device_codename=$DEVICE_DEVICE"
  echo "android_release=$(adb shell getprop ro.build.version.release | tr -d '\r')"
  echo "sdk=$(adb shell getprop ro.build.version.sdk | tr -d '\r')"
  echo "build_fingerprint=$(adb shell getprop ro.build.fingerprint | tr -d '\r')"
  echo "total_memory_kb=$(adb shell cat /proc/meminfo | awk '/MemTotal/ {print $2}')"
  echo "battery_level=$(adb shell dumpsys battery | awk -F': ' '/level:/ {print $2; exit}')"
} | tee "$OUT/device-info.txt"

adb shell run-as "$PACKAGE" test -s "$MODEL"
adb shell run-as "$PACKAGE" test -s "$MODEL.sha256"
DEVICE_SHA="$(adb shell run-as "$PACKAGE" sha256sum "$MODEL" | awk '{print $1}' | tr -d '\r')"
MARKER_SHA="$(adb shell run-as "$PACKAGE" cat "$MODEL.sha256" | tr -d '\r\n')"
test "$DEVICE_SHA" = "$EXPECTED_MODEL_SHA"
test "$MARKER_SHA" = "$EXPECTED_MODEL_SHA"
echo "model_sha256=$DEVICE_SHA" | tee "$OUT/model-verification.txt"

capture_snapshot() {
  local label="$1"
  adb shell dumpsys meminfo "$PACKAGE" > "$OUT/$label-meminfo.txt"
  adb shell dumpsys thermalservice > "$OUT/$label-thermal.txt" 2>&1 || true
  adb shell dumpsys battery > "$OUT/$label-battery.txt"
}

run_acceptance() {
  local method="$1"
  local output="$2"
  local expected_metrics="$3"
  local metric_pattern="$4"
  local status=0
  local metrics_file="$OUT/${output%.txt}-metrics.txt"
  adb logcat -c
  adb shell am instrument -w \
    -e jarvis.requireOfflineModel true \
    -e class "$PACKAGE.LiteRtOfflineInferenceInstrumentedTest#$method" \
    "$RUNNER" 2>&1 | tee "$OUT/$output" || status=$?
  if [[ "$status" -ne 0 ]] || ! grep -q 'OK (1 test)' "$OUT/$output"; then
    echo "Acceptance test failed: $method" >&2
    return 1
  fi

  adb logcat -d -v threadtime -s JARVIS_OFFLINE_ACCEPTANCE:I '*:S' > "$metrics_file"
  local actual_metrics
  actual_metrics="$(grep -c "$metric_pattern" "$metrics_file" || true)"
  if [[ "$actual_metrics" -ne "$expected_metrics" ]]; then
    echo "Expected $expected_metrics runtime metric records for $method; captured $actual_metrics." >&2
    return 1
  fi
  if [[ "$method" == "sustainedOfflineInferenceRemainsResponsiveAcrossTenTurns" ]] &&
      ! grep -q 'soakComplete turns=10, peakPssKb=' "$metrics_file"; then
    echo "Ten-turn soak completion and peak-memory summary were not captured." >&2
    return 1
  fi
  echo "Captured $actual_metrics/$expected_metrics runtime metric records for $method."
}

capture_snapshot before-tests
run_acceptance verifiedModelRunsSeveralOfflineTurnsAndCanBeUnloaded baseline.txt 3 'turn=[0-9].*elapsedMs='
capture_snapshot after-baseline
run_acceptance repeatedEngineUnloadReloadCyclesRemainUsable reload-cycles.txt 6 'reloadCycle=[0-9].*elapsedMs='
capture_snapshot after-reload-cycles
run_acceptance sustainedOfflineInferenceRemainsResponsiveAcrossTenTurns ten-turn-soak.txt 10 'soakTurn=[0-9].*elapsedMs=.*totalPssKb=.*peakPssKb='
capture_snapshot after-soak

echo "Physical-device offline acceptance completed. Review $OUT for device, thermal, memory, and latency evidence."
