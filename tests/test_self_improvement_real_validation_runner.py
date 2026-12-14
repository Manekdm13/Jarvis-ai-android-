"""Prove validation fails closed until a qualified remote sandbox exists."""
import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_validation_runner_acceptance", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class ValidationSandboxGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.workspaces = Path(self.temp.name) / "workspaces"
        self.target = self.workspaces / "validation-runner"
        self.target.mkdir(parents=True)
        self.patch = patch.object(workspace, "WORKSPACES", self.workspaces)
        self.patch.start()
        self.mission = {"id": "validation-runner", "max_build_minutes": 1}

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_every_allowlisted_validation_group_fails_closed_without_running_commands(self):
        checks = [
            ["python_tests"],
            ["worker_tests"],
            ["android_unit"],
            ["android_build"],
            ["python_tests", "worker_tests", "android_unit", "android_build"],
        ]
        with patch.object(workspace, "run") as run:
            for selected in checks:
                with self.subTest(checks=selected):
                    result = workspace.validate({"checks": selected}, self.mission)
                    self.assertFalse(result["ok"])
                    self.assertTrue(result["blocked"])
                    self.assertEqual("blocked_sandbox_unavailable", result["status"])
                    self.assertEqual([], result["results"])
                    self.assertIn("Termux/device host", result["error"])
                    self.assertIn("not a sandbox", result["error"])
            run.assert_not_called()

    def test_unknown_command_is_rejected_before_sandbox_blocker(self):
        with patch.object(workspace, "run") as run:
            with self.assertRaises(workspace.WorkspaceError):
                workspace.validate({"checks": ["rm -rf /"]}, self.mission)
            run.assert_not_called()

    def test_missing_workspace_is_rejected_without_starting_validation(self):
        mission = dict(self.mission, id="missing-workspace")
        with patch.object(workspace, "run") as run:
            with self.assertRaises(workspace.WorkspaceError):
                workspace.validate({"checks": ["worker_tests"]}, mission)
            run.assert_not_called()

    def test_no_environment_flag_can_enable_host_execution(self):
        with patch.dict(os.environ, {
            "JARVIS_SELF_IMPROVEMENT_ALLOW_HOST_VALIDATION": "1",
            "JARVIS_ALLOW_UNSAFE_HOST_VALIDATION": "1",
            "JARVIS_VALIDATION_SANDBOX": "host",
        }), patch.object(workspace, "run") as run:
            result = workspace.validate({"checks": ["worker_tests"]}, self.mission)
            self.assertEqual("blocked_sandbox_unavailable", result["status"])
            self.assertTrue(result["blocked"])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
