"""Tests for the Termux:Boot launcher without requiring an Android device."""
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "termux" / "boot" / "10-jarvis-agent"


class TermuxBootLauncherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "home"
        self.home.mkdir()
        self.bin = Path(self.temp.name) / "bin"
        self.bin.mkdir()
        self.project = self.home / "Jarvis-ai-android-"
        (self.project / "scripts").mkdir(parents=True)
        (self.project / "scripts" / "jarvis_termux_agent.py").write_text("# fixture\n")
        (self.project / "termux" / "boot").mkdir(parents=True)
        shutil.copy2(ROOT / "termux" / "boot" / "jarvis-agent-supervisor", self.project / "termux" / "boot" / "jarvis-agent-supervisor")
        self.calls = Path(self.temp.name) / "calls"
        self.env = os.environ.copy()
        self.env.update({
            "HOME": str(self.home),
            "JARVIS_PROJECT_DIR": str(self.project),
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "CALLS_FILE": str(self.calls),
        })
        self._stub("pgrep", '#!/bin/sh\n[ "${PGREP_MATCH:-0}" = "1" ]\n')
        self._stub("termux-wake-lock", '#!/bin/sh\necho wake-lock >> "$CALLS_FILE"\n')
        self._stub("python", '#!/bin/sh\necho "python $*" >> "$CALLS_FILE"\n')
        self._stub("nohup", '#!/bin/sh\necho "nohup $*" >> "$CALLS_FILE"\nexit 0\n')

    def tearDown(self):
        self.temp.cleanup()

    def _stub(self, name, content):
        path = self.bin / name
        path.write_text(content)
        path.chmod(0o755)

    def run_launcher(self, extra_env=None):
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(["/bin/sh", str(LAUNCHER)], env=env, text=True,
                              capture_output=True, timeout=10)

    def test_launcher_is_valid_posix_shell(self):
        result = subprocess.run(["/bin/sh", "-n", str(LAUNCHER)], capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_starts_agent_with_wake_lock_and_persistent_log(self):
        result = self.run_launcher()
        self.assertEqual(0, result.returncode, result.stderr)
        calls = self.calls.read_text()
        self.assertIn("wake-lock", calls)
        self.assertIn("nohup ", calls)
        self.assertIn(str(self.project / "scripts" / "jarvis_termux_agent.py"), calls)
        self.assertTrue((self.home / ".local/state/jarvis-termux-agent/logs/boot-agent.log").exists())
        self.assertTrue((self.home / ".local/state/jarvis-termux-agent/agent.pid").exists())

    def test_skips_when_agent_process_is_already_running(self):
        result = self.run_launcher({"PGREP_MATCH": "1"})
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(self.calls.exists())

    def test_skips_when_pid_file_points_to_live_process(self):
        pid_file = self.home / ".local/state/jarvis-termux-agent/agent.pid"
        pid_file.parent.mkdir(parents=True)
        pid_file.write_text(str(os.getpid()))
        result = self.run_launcher()
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertFalse(self.calls.exists())



    def test_restarts_when_pid_file_is_stale_after_process_death_or_reboot(self):
        state = self.home / ".local/state/jarvis-termux-agent"
        state.mkdir(parents=True)
        stale_pid = "99999999"
        (state / "agent.pid").write_text(stale_pid + "\\n")

        result = self.run_launcher()
        self.assertEqual(0, result.returncode, result.stderr)

        # A stale PID must not suppress the boot launcher. The new supervisor PID
        # replaces the dead process marker and the normal startup path is used.
        new_pid = (state / "agent.pid").read_text().strip()
        self.assertTrue(new_pid.isdigit())
        self.assertNotEqual(stale_pid, new_pid)
        calls = self.calls.read_text()
        self.assertIn("wake-lock", calls)
        self.assertIn("nohup ", calls)
        self.assertIn(str(self.project / "scripts" / "jarvis_termux_agent.py"), calls)

    def test_missing_checkout_fails_without_starting(self):
        (self.project / "scripts" / "jarvis_termux_agent.py").unlink()
        result = self.run_launcher()
        self.assertNotEqual(0, result.returncode)
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
