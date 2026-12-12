"""Unit tests for the read-only Termux device acceptance probe."""
import subprocess
import tempfile
import unittest
from pathlib import Path

from scripts.jarvis_termux_device_acceptance import collect_diagnostics


class DeviceAcceptanceProbeTests(unittest.TestCase):
    def make_runner(self, props=None, boot=True, whitelist=True, appops="allow"):
        props = props or {
            "ro.product.manufacturer": "Xiaomi",
            "ro.product.model": "23129RAA4G",
            "ro.product.device": "sapphire",
            "ro.build.version.release": "15",
            "ro.build.version.sdk": "35",
            "ro.product.cpu.abi": "arm64-v8a",
            "ro.miui.ui.version.name": "OS2.0",
        }

        def runner(command, **kwargs):
            key = tuple(command)
            if command[0] == "getprop":
                value = props.get(command[1], "")
            elif key == ("pm", "path", "com.termux.boot"):
                value = "package:/data/app/com.termux.boot/base.apk" if boot else ""
            elif key == ("dumpsys", "deviceidle", "whitelist"):
                value = "system,com.android.shell\nuser,com.termux" if whitelist else ""
            elif key == ("cmd", "appops", "get", "com.termux", "RUN_IN_BACKGROUND"):
                value = "RUN_IN_BACKGROUND: " + appops if appops else ""
            else:
                value = ""
            return subprocess.CompletedProcess(command, 0 if value else 1, value, "")

        return runner

    def make_home(self):
        temp = tempfile.TemporaryDirectory()
        home = Path(temp.name)
        launcher = home / ".termux" / "boot" / "10-jarvis-agent"
        launcher.parent.mkdir(parents=True)
        launcher.write_text("#!/bin/sh\n")
        launcher.chmod(0o755)
        return temp, home

    def test_recognizes_target_redmi_note_13_and_termux_prerequisites(self):
        temp, home = self.make_home()
        self.addCleanup(temp.cleanup)
        result = collect_diagnostics(
            runner=self.make_runner(),
            environ={"PREFIX": "/data/data/com.termux/files/usr"},
            home=home,
            which=lambda name: "/usr/bin/" + name if name in ("python", "termux-wake-lock") else None,
            gateway_probe=lambda url: ("pass", "Mock public health check passed."),
        )
        self.assertEqual("ready_for_device_trial", result["summary"]["verdict"])
        self.assertEqual("pass", next(x for x in result["checks"] if x["name"] == "target_device")["status"])
        self.assertTrue(result["read_only"])
        self.assertIn("does not reboot", result["limitations"][0])

    def test_reports_wrong_device_and_missing_termux_as_failures(self):
        temp, home = self.make_home()
        self.addCleanup(temp.cleanup)
        result = collect_diagnostics(
            runner=self.make_runner(props={"ro.product.model": "Other Phone"}),
            environ={},
            home=home,
            which=lambda name: None,
            gateway_probe=lambda url: ("warn", "Network unavailable in test."),
        )
        self.assertEqual("needs_attention", result["summary"]["verdict"])
        failed = {x["name"] for x in result["checks"] if x["status"] == "fail"}
        self.assertIn("target_device", failed)
        self.assertIn("termux_runtime", failed)
        self.assertIn("python", failed)

    def test_unknown_background_policy_is_warning_not_false_pass(self):
        temp, home = self.make_home()
        self.addCleanup(temp.cleanup)
        result = collect_diagnostics(
            runner=self.make_runner(whitelist=False, appops=""),
            environ={"PREFIX": "/data/data/com.termux/files/usr"},
            home=home,
            which=lambda name: "/usr/bin/python" if name == "python" else None,
            gateway_probe=lambda url: ("warn", "Network unavailable in test."),
        )
        checks = {x["name"]: x["status"] for x in result["checks"]}
        self.assertEqual("warn", checks["battery_optimization_whitelist"])
        self.assertEqual("warn", checks["background_appop"])
        self.assertEqual("trial_with_warnings", result["summary"]["verdict"])


if __name__ == "__main__":
    unittest.main()
