#!/usr/bin/env python3
"""Read-only Redmi Note 13 4G / Termux acceptance probe for JARVIS."""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import urllib.parse
from pathlib import Path

EXPECTED_MODEL_CODE = "23129RAA4G"
DEFAULT_GATEWAY = "https://jarvis-ai-gateway.juttfaizan794.workers.dev"
BOOT_PACKAGE = "com.termux.boot"
BOOT_LAUNCHER = "10-jarvis-agent"


def _run(command, runner=None):
    runner = runner or subprocess.run
    try:
        result = runner(command, capture_output=True, text=True, timeout=5, check=False)
        return (result.stdout or "").strip() if result.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _probe_gateway(gateway):
    """Call only the public, unauthenticated health endpoint; never send device credentials."""
    try:
        parsed = urllib.parse.urlsplit(gateway)
        if parsed.scheme != "https" or not parsed.netloc:
            return "warn", "Gateway URL is not a valid HTTPS URL."
        request = urllib.request.Request(
            gateway.rstrip("/") + "/v1/health",
            headers={"Accept": "application/json", "User-Agent": "JARVIS-Device-Acceptance/1"},
        )
        with urllib.request.urlopen(request, timeout=8) as response:
            payload = json.loads(response.read(65536).decode("utf-8"))
            if response.status == 200 and payload.get("ok") is True:
                return "pass", "Public gateway health endpoint returned ok."
            return "warn", "Gateway responded but did not report healthy status."
    except Exception as exc:
        return "warn", "Gateway health check unavailable: " + type(exc).__name__ + "."


def collect_diagnostics(runner=None, environ=None, home=None, which=None,
                        gateway=None, gateway_probe=None):
    """Collect only device/runtime capability facts; never reads credentials or user files."""
    env = dict(os.environ if environ is None else environ)
    home_path = Path(home or env.get("HOME") or str(Path.home()))
    which = which or shutil.which

    def prop(name):
        return _run(["getprop", name], runner)

    manufacturer = prop("ro.product.manufacturer") or prop("ro.product.vendor.manufacturer")
    model = prop("ro.product.model") or prop("ro.product.vendor.model")
    device = prop("ro.product.device")
    android_release = prop("ro.build.version.release")
    sdk = prop("ro.build.version.sdk")
    abi = prop("ro.product.cpu.abi") or prop("ro.product.cpu.abilist")
    hyperos = prop("ro.miui.ui.version.name") or prop("ro.miui.ui.version.code")

    identity = " ".join((manufacturer, model, device, abi)).casefold()
    model_known = bool(manufacturer or model or device)
    target_match = EXPECTED_MODEL_CODE.casefold() in identity or "redmi note 13" in identity

    prefix = env.get("PREFIX", "")
    gateway_url = gateway or env.get("JARVIS_AI_GATEWAY_URL") or DEFAULT_GATEWAY
    gateway_status, gateway_detail = (gateway_probe or _probe_gateway)(gateway_url)
    termux_context = bool(prefix and "com.termux" in prefix)
    python_path = which("python") or which("python3") or ""
    wake_lock_path = which("termux-wake-lock") or ""
    boot_app = _run(["pm", "path", BOOT_PACKAGE], runner)
    whitelist = _run(["dumpsys", "deviceidle", "whitelist"], runner)
    appops = _run(["cmd", "appops", "get", "com.termux", "RUN_IN_BACKGROUND"], runner)

    repo_root = Path(__file__).resolve().parents[1]
    repo_launcher = repo_root / "termux" / "boot" / BOOT_LAUNCHER
    installed_launcher = home_path / ".termux" / "boot" / BOOT_LAUNCHER
    launcher_present = installed_launcher.is_file() and os.access(installed_launcher, os.X_OK)
    termux_whitelisted = "com.termux" in whitelist
    appops_allows_background = "allow" in appops.casefold() if appops else None

    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    add("target_device", "pass" if target_match else ("warn" if not model_known else "fail"),
        "Matched Redmi Note 13 4G model code/name." if target_match else
        ("Android did not expose a readable model identity." if not model_known else
         "Detected a different model; expected Redmi Note 13 4G / 23129RAA4G."))
    add("termux_runtime", "pass" if termux_context else "fail",
        "Running inside a Termux PREFIX." if termux_context else
        "Not running inside the Termux app environment.")
    add("python", "pass" if python_path else "fail",
        python_path or "Python executable not found on PATH.")
    add("arm64_abi", "pass" if "arm64-v8a" in abi else ("warn" if not abi else "fail"),
        abi or "Android ABI property unavailable.")
    add("termux_boot_app", "pass" if boot_app else "fail",
        "Termux:Boot package is installed." if boot_app else
        "Termux:Boot package was not detected (com.termux.boot).")
    add("wake_lock_command", "pass" if wake_lock_path else "warn",
        wake_lock_path or "termux-wake-lock not found; background CPU wake protection is unavailable.")
    add("boot_launcher_installed", "pass" if launcher_present else "fail",
        str(installed_launcher) if launcher_present else
        "Executable launcher missing from ~/.termux/boot/; repository copy: " +
        ("present" if repo_launcher.is_file() else "missing") + ".")
    add("battery_optimization_whitelist", "pass" if termux_whitelisted else "warn",
        "Termux appears in Android device-idle whitelist." if termux_whitelisted else
        "Could not confirm Termux is exempt from Doze/battery optimization.")
    add("background_appop", "pass" if appops_allows_background is True else
        ("warn" if appops_allows_background is None else "fail"),
        appops or "Android did not expose RUN_IN_BACKGROUND app-op status.")
    add("gateway_health", gateway_status, gateway_detail)
    add("hyperos_version", "pass" if hyperos else "warn",
        hyperos or "HyperOS/MIUI version property unavailable.")
    add("android_version", "pass" if android_release else "warn",
        ("Android " + android_release + " (SDK " + sdk + ")") if android_release else
        "Android version property unavailable.")

    failures = sum(item["status"] == "fail" for item in checks)
    warnings = sum(item["status"] == "warn" for item in checks)
    return {
        "schema_version": 1,
        "probe": "jarvis-termux-device-acceptance",
        "read_only": True,
        "device": {
            "manufacturer": manufacturer or "unknown",
            "model": model or "unknown",
            "device_code": device or "unknown",
            "android_release": android_release or "unknown",
            "android_sdk": sdk or "unknown",
            "hyperos_version": hyperos or "unknown",
            "abi": abi or "unknown",
            "gateway_host": urllib.parse.urlsplit(gateway_url).netloc or "unknown",
        },
        "runtime": {
            "python": sys.version.split()[0],
            "python_path": python_path or "missing",
            "platform": platform.platform(),
            "termux_prefix_detected": termux_context,
        },
        "checks": checks,
        "summary": {
            "passed": sum(item["status"] == "pass" for item in checks),
            "warnings": warnings,
            "failed": failures,
            "verdict": "needs_attention" if failures else
                       ("ready_for_device_trial" if warnings == 0 else "trial_with_warnings"),
        },
        "limitations": [
            "This probe does not reboot the phone, kill processes, change settings, or install apps.",
            "A green result does not prove HyperOS will preserve background execution; a real reboot and idle-soak test is still required.",
            "The probe does not read device tokens, gateway credentials, messages, contacts, photos, or account data.",
        ],
    }


def main():
    import argparse
    parser = argparse.ArgumentParser(description="Read-only JARVIS Termux device acceptance probe")
    parser.add_argument("--gateway", default=None, help="Optional HTTPS JARVIS gateway URL")
    args = parser.parse_args()
    result = collect_diagnostics(gateway=args.gateway)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 1 if result["summary"]["failed"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
