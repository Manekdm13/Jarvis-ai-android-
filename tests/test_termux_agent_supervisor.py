"""Tests for bounded Termux agent crash supervision."""
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUPERVISOR = ROOT / "termux" / "boot" / "jarvis-agent-supervisor"


class TermuxAgentSupervisorTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.calls = self.root / "agent-calls"
        self.sleeps = self.root / "sleep-calls"
        self.python = self.bin / "python"
        self.python.write_text(
            '#!/bin/sh\necho run >> "$AGENT_CALLS"\nexit 7\n'
        )
        self.python.chmod(0o755)
        sleep = self.bin / "sleep"
        sleep.write_text('#!/bin/sh\necho "$1" >> "$SLEEP_CALLS"\nexit 0\n')
        sleep.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update({
            "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
            "AGENT_CALLS": str(self.calls),
            "SLEEP_CALLS": str(self.sleeps),
            "JARVIS_AGENT_MAX_RESTARTS": "2",
            "JARVIS_AGENT_RESTART_DELAY": "1",
            "JARVIS_AGENT_MAX_DELAY": "2",
        })

    def tearDown(self):
        self.temp.cleanup()

    def test_supervisor_is_valid_posix_shell(self):
        result = subprocess.run(["/bin/sh", "-n", str(SUPERVISOR)],
                                capture_output=True, text=True)
        self.assertEqual(0, result.returncode, result.stderr)

    def test_restarts_after_crashes_then_stops_at_bounded_limit(self):
        result = subprocess.run(
            ["/bin/sh", str(SUPERVISOR), str(self.python), "agent.py"],
            env=self.env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(7, result.returncode, result.stdout + result.stderr)
        self.assertEqual(3, len(self.calls.read_text().splitlines()))
        self.assertEqual(["1", "2"], self.sleeps.read_text().splitlines())
        self.assertIn("restart budget exhausted", result.stderr)

    def test_exponential_backoff_never_exceeds_configured_maximum(self):
        env = dict(self.env)
        env["JARVIS_AGENT_MAX_RESTARTS"] = "4"
        result = subprocess.run(
            ["/bin/sh", str(SUPERVISOR), str(self.python), "agent.py"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(7, result.returncode, result.stdout + result.stderr)
        self.assertEqual(5, len(self.calls.read_text().splitlines()))
        self.assertEqual(["1", "2", "2", "2"], self.sleeps.read_text().splitlines())

    def test_sigterm_stops_child_without_restarting_it(self):
        long_running_agent = self.bin / "python-long-running"
        long_running_agent.write_text(
            '#!/bin/sh\necho started >> "$AGENT_CALLS"\nexec /bin/sleep 30\n'
        )
        long_running_agent.chmod(0o755)
        process = subprocess.Popen(
            ["/bin/sh", str(SUPERVISOR), str(long_running_agent), "agent.py"],
            env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and not self.calls.exists():
                if process.poll() is not None:
                    break
                time.sleep(0.02)
            self.assertTrue(self.calls.exists(), "supervised child did not start")
            process.terminate()
            stdout, stderr = process.communicate(timeout=5)
            self.assertEqual(0, process.returncode, stdout + stderr)
            self.assertIn("Supervisor stopped by local shutdown", stderr)
            self.assertEqual(["started"], self.calls.read_text().splitlines())
            self.assertFalse(self.sleeps.exists(), "intentional shutdown must not trigger retry")
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)

    def test_invalid_retry_configuration_fails_closed(self):
        env = dict(self.env)
        env["JARVIS_AGENT_MAX_RESTARTS"] = "many"
        result = subprocess.run(
            ["/bin/sh", str(SUPERVISOR), str(self.python), "agent.py"],
            env=env, capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(2, result.returncode)
        self.assertIn("Invalid supervisor retry configuration", result.stderr)
        self.assertFalse(self.calls.exists())


if __name__ == "__main__":
    unittest.main()
