"""Acceptance tests for one real 21-specialist executor step.

These tests exercise the persisted roadmap, repository-index prerequisite, isolated
patch application, fixed validation gate, local commit, and truthful failure state.
"""
import importlib.util
import json
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_workspace_executor_acceptance", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class SpecialistExecutorAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS tests"], cwd=self.root, check=True)
        (self.root / "worker" / "src").mkdir(parents=True)
        (self.root / "worker" / "src" / "sample.ts").write_text("export const answer = 1;\\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "executor acceptance fixture"], cwd=self.root, check=True)
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()
        self.workspaces = Path(self.temp.name) / "workspaces"
        self.patches = [
            patch.object(workspace, "ROOT", self.root),
            patch.object(workspace, "WORKSPACES", self.workspaces),
            patch.object(workspace, "MISSION_LEDGER_ROOT", self.workspaces / "ledger"),
        ]
        for item in self.patches:
            item.start()
        now = int(time.time() * 1000)
        self.mission = {
            "id": "executor-acceptance",
            "approved_by_user": True,
            "created_at_ms": now - 1000,
            "expires_at_ms": now + 3_600_000,
            "max_changed_files": 2,
            "max_build_minutes": 1,
            "allowed_paths": ["worker/src"],
        }
        plan = workspace._ROADMAP.build_mission_plan()
        workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        # The first executor step must finish repository intelligence before any
        # specialist is allowed to run.
        first = workspace.execute_next_task({"base_revision": self.base}, self.mission)
        self.assertEqual("repo_intelligence", first["task_id"])
        self.assertEqual("tools", first["next_task"]["id"])

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_one_specialist_is_implemented_validated_committed_and_advanced(self):
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\\n"
            "--- a/worker/src/sample.ts\\n"
            "+++ b/worker/src/sample.ts\\n"
            "@@ -1 +1 @@\\n"
            "-export const answer = 1;\\n"
            "+export const answer = 42;\\n"
        )
        model_reply = json.dumps({"summary": "Implement a verified tools specialist slice", "patch": patch_text})
        validation = {
            "ok": True,
            "results": [
                {"check": "worker_tests", "command": "npm --prefix worker test", "exit_code": 0},
                {"check": "worker_tests", "command": "npm --prefix worker run typecheck", "exit_code": 0},
                {"check": "android_unit", "command": "./gradlew testDebugUnitTest", "exit_code": 0},
                {"check": "android_build", "command": "./gradlew assembleDebug", "exit_code": 0},
            ],
        }
        with patch.object(workspace, "ask_model", return_value=model_reply), \\
             patch.object(workspace, "validate", return_value=validation):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertTrue(result["ok"])
        self.assertEqual("tools", result["task_id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual(["worker/src/sample.ts"], result["changed_files"])
        self.assertNotEqual(self.base, result["revision"])
        self.assertEqual("42", (Path(result["workspace"]) / "worker/src/sample.ts").read_text().split("=")[1].strip(" ;\\n"))
        self.assertEqual("", subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=result["workspace"], text=True
        ))
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        tools_task = next(item for item in record["tasks"] if item["id"] == "tools")
        self.assertEqual("completed", tools_task["status"])
        self.assertTrue(tools_task["evidence"][-1]["passed"])
        self.assertEqual(result["revision"], tools_task["evidence"][-1]["revision"])
        self.assertEqual("brain", result["next_task"]["id"])
        report = json.loads(workspace.validation_report_path(self.mission).read_text(encoding="utf-8"))
        self.assertEqual(result["revision"], report["revision"])
        self.assertEqual(self.base, report["base_revision"])

    def test_empty_model_patch_marks_specialist_failed_not_completed(self):
        model_reply = json.dumps({"summary": "No safe implementation can be proposed", "patch": ""})
        with patch.object(workspace, "ask_model", return_value=model_reply):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertFalse(result["ok"])
        self.assertEqual("tools", result["task_id"])
        self.assertEqual("failed", result["status"])
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        tools_task = next(item for item in record["tasks"] if item["id"] == "tools")
        self.assertEqual("failed", tools_task["status"])
        self.assertFalse(tools_task["evidence"][-1]["passed"])
        self.assertEqual(self.base, subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.root, text=True
        ).strip())


if __name__ == "__main__":
    unittest.main()
