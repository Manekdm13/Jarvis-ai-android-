"""Acceptance tests for one real 21-specialist executor step."""
import importlib.util
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_workspace_executor_acceptance", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


def passing_validation(mission):
    target = workspace.workspace_for(mission)
    changed = set(
        workspace.git(target, "diff", "--name-only", "HEAD").splitlines()
        + workspace.git(target, "ls-files", "--others", "--exclude-standard").splitlines()
    )
    file_hashes = {
        relative: __import__("hashlib").sha256((target / relative).read_bytes()).hexdigest()
        for relative in sorted(changed)
    }
    return {
        "ok": True,
        "results": [
            {"check": "python_tests", "command": "fixture Python tests", "exit_code": 0},
            {"check": "worker_tests", "command": "fixture Worker tests", "exit_code": 0},
        ],
        "attempt_id": "attempt-test-supervisor",
        "receipt_sha256": "a" * 64,
        "workspace_digest": "b" * 64,
        "workspace_file_sha256": file_hashes,
    }


class SpecialistExecutorAcceptanceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS tests"], cwd=self.root, check=True)
        (self.root / "worker" / "src").mkdir(parents=True)
        (self.root / "worker" / "src" / "sample.ts").write_text("export const answer = 1;\n", encoding="utf-8")
        (self.root / "worker" / "src" / "voice_recognition.ts").write_text(
            "export const voiceRecognition = 'wake word and speech recognition';\n", encoding="utf-8"
        )
        (self.root / "worker" / "src" / "food_science.ts").write_text(
            "export const foodScience = 'HACCP and moisture analysis';\n", encoding="utf-8"
        )
        (self.root / "tests").mkdir(parents=True)
        (self.root / "tests" / "test_specialist_acceptance.py").write_text(
            'def test_specialist_output_matches_implementation():\n'
            '    assert "answer = 1" in open("worker/src/sample.ts", encoding="utf-8").read()\n',
            encoding="utf-8",
        )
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
            "allowed_paths": ["worker/src", "tests"],
        }
        plan = workspace._ROADMAP.build_mission_plan()
        workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
            authorization={
                "allowed_paths": self.mission["allowed_paths"],
                "max_changed_files": self.mission["max_changed_files"],
                "max_build_minutes": self.mission["max_build_minutes"],
            },
        )
        first = workspace.execute_next_task({"base_revision": self.base}, self.mission)
        self.assertEqual("repo_intelligence", first["task_id"])
        self.assertEqual("tools", first["next_task"]["id"])

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_specialist_acceptance_requires_source_and_test_changes(self):
        self.assertFalse(workspace._specialist_patch_has_source_and_test(["worker/src/brain.ts"]))
        self.assertFalse(workspace._specialist_patch_has_source_and_test(["tests/README.md"]))
        self.assertFalse(workspace._specialist_patch_has_source_and_test(["tests/test_brain.py"]))
        self.assertTrue(workspace._specialist_patch_has_source_and_test([
            "worker/src/brain.ts", "tests/test_brain.py"
        ]))

    def test_specialist_executor_retries_source_only_patch_until_test_is_added(self):
        source_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
        )
        test_patch = (
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        with (
            patch.object(workspace, "ask_model", side_effect=[
                json.dumps({"summary": "First patch omits regression coverage", "patch": source_patch}),
                json.dumps({"summary": "Add the missing specialist regression test", "patch": test_patch}),
            ]) as ask,
            patch.object(workspace, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)) as validate,
        ):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertTrue(result["ok"], result)
        self.assertEqual("completed", result["status"])
        self.assertEqual(2, ask.call_count)
        self.assertEqual(1, validate.call_count)
        self.assertIn("acceptance_error", result["attempts"][0])
        self.assertFalse(result["attempts"][0]["validation_ok"])
        self.assertTrue(result["attempts"][1]["validation_ok"])
        self.assertEqual(
            ["tests/test_specialist_acceptance.py", "worker/src/sample.ts"],
            result["changed_files"],
        )

    def test_android_improve_command_waits_for_dedicated_host_without_termux_dispatch(self):
        root = Path(__file__).resolve().parents[1]
        activity = (root / "app/src/main/java/com/manekdm13/jarvis/MainActivity.kt").read_text(
            encoding="utf-8"
        )
        command = (root / "app/src/main/java/com/manekdm13/jarvis/JarvisSelfImprovementCommand.kt").read_text(
            encoding="utf-8"
        )
        mission = (root / "app/src/main/java/com/manekdm13/jarvis/JarvisSelfImprovementMission.kt").read_text(
            encoding="utf-8"
        )
        store = (root / "app/src/main/java/com/manekdm13/jarvis/JarvisSelfImprovementMissionStore.kt").read_text(
            encoding="utf-8"
        )
        self.assertIn("store.save(mission)", activity)
        self.assertIn("AiGatewayClient.createCanonicalMission(gatewayUrl, mission)", activity)
        self.assertIn("executionEnabled", activity)
        self.assertIn("WAITING_FOR_DEDICATED_HOST", activity)
        self.assertIn("getCanonicalMissionStatus(gatewayUrl, missionId)", activity)
        self.assertNotIn('.put("operation", "start_or_resume_mission")', activity)
        self.assertNotIn("pairingClient.dispatch(gatewayUrl, missionPayload)", activity)
        self.assertNotIn("dispatchDedicatedHostMission(gatewayUrl, mission)", activity)
        self.assertIn("WAITING_FOR_DEDICATED_HOST", mission)
        self.assertIn("findLegacyTermuxMissionsToPause", store)
        self.assertNotIn('.put("operation", "autonomous")', activity)
        self.assertNotIn("createCapabilityAcquisitionMission", command)

    def test_validation_checks_follow_changed_project_paths(self):
        python_only = ["python_tests"]
        self.assertEqual(
            python_only + ["worker_tests"],
            workspace.validation_checks_for_paths([
                "worker/src/brain.ts", "worker/test/brain.test.mjs",
                "tests/test_specialist.py",
            ]),
        )
        self.assertEqual(
            python_only + ["android_unit", "android_build"],
            workspace.validation_checks_for_paths([
                "app/src/main/java/com/manekdm13/jarvis/MainActivity.kt",
                "app/src/test/java/com/manekdm13/jarvis/MainActivityTest.kt",
            ]),
        )
        self.assertEqual(
            python_only + ["android_unit", "android_build"],
            workspace.validation_checks_for_paths(["gradle/wrapper/gradle-wrapper.properties"]),
        )

    def test_topic_directed_context_prioritizes_relevant_source_over_unrelated_domain(self):
        mission = dict(self.mission, goal="Improve this JARVIS capability immediately: voice recognition")
        context = workspace.model_context(self.root, mission)
        voice_position = context.index("--- worker/src/voice_recognition.ts ---")
        food_position = context.index("--- worker/src/food_science.ts ---")
        self.assertLess(voice_position, food_position)
        self.assertIn("Mission focus: voice, recognition", context)

    def test_one_specialist_is_implemented_validated_committed_and_advanced(self):
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        model_reply = json.dumps({"summary": "Implement a verified tools specialist slice", "patch": patch_text})
        with (
            patch.object(workspace, "ask_model", return_value=model_reply),
            patch.object(workspace, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)),
        ):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertTrue(result["ok"])
        self.assertEqual("tools", result["task_id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual(["tests/test_specialist_acceptance.py", "worker/src/sample.ts"], result["changed_files"])
        self.assertNotEqual(self.base, result["revision"])
        self.assertEqual("42", (workspace.workspace_for(self.mission) / "worker/src/sample.ts").read_text().split("=")[1].strip(" ;\n"))
        self.assertEqual("", subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=workspace.workspace_for(self.mission), text=True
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

    def test_evaluator_dispatches_selected_specialist_through_real_executor_and_commits(self):
        root_record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        decision = workspace._EVALUATOR.evaluate_and_decide(root_record, {"cycle_history": []})
        self.assertEqual("tools", decision["selected"]["target_id"])
        self.assertGreater(decision["selected"]["score"], 0)

        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        model_reply = json.dumps({
            "summary": "Improve the evaluator-selected tools specialist with a verified source/test change",
            "patch": patch_text,
        })
        check_code = (
            "from pathlib import Path; import sys; "
            "sys.exit(0 if 'answer = 42' in Path('worker/src/sample.ts').read_text() "
            "and 'answer = 42' in Path('tests/test_specialist_acceptance.py').read_text() else 7)"
        )
        real_checks = {
            name: [[sys.executable, "-c", check_code]]
            for name in ("python_tests", "worker_tests")
        }
        cycle_id = "executor-acceptance-c1"
        real_validate = workspace.validate
        with (
            patch.object(workspace, "ask_model", return_value=model_reply) as ask,
            patch.object(workspace, "CHECKS", real_checks),
            patch.object(workspace, "validate", side_effect=lambda req, mission: {
                **real_validate(req, mission, _allow_local_execution_for_test=True),
                "attempt_id": "attempt-test-local",
                "receipt_sha256": "c" * 64,
                "workspace_digest": "d" * 64,
            }),
        ):
            result = workspace._execute_evaluated_specialist_cycle(
                {"base_revision": self.base}, self.mission, root_record,
                decision, cycle_id, self.base,
            )

        self.assertTrue(result["ok"], result)
        self.assertEqual("completed", result["status"])
        self.assertEqual("tools", result["specialist_target_id"])
        self.assertEqual(1, ask.call_count)
        self.assertEqual(
            ["tests/test_specialist_acceptance.py", "worker/src/sample.ts"],
            result["changed_files"],
        )
        self.assertNotEqual(self.base, result["revision"])

        cycle_mission = dict(
            self.mission, id=cycle_id, goal=decision["objective"],
            evaluation_decision=decision, specialist_target_id="tools",
        )
        cycle_record = workspace._LEDGER.load_mission(cycle_id, workspace.MISSION_LEDGER_ROOT)
        implementation_task = next(item for item in cycle_record["tasks"] if item["id"] == "implement")
        self.assertEqual("completed", implementation_task["status"])
        self.assertTrue(implementation_task["evidence"][-1]["passed"])
        self.assertEqual(result["revision"], implementation_task["evidence"][-1]["revision"])
        self.assertEqual(
            result["revision"],
            json.loads(workspace.validation_report_path(cycle_mission).read_text())["revision"],
        )
        self.assertIn("answer = 42", (
            workspace.workspace_for(cycle_mission) / "worker/src/sample.ts"
        ).read_text(encoding="utf-8"))

        unchanged_root = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        tools_task = next(item for item in unchanged_root["tasks"] if item["id"] == "tools")
        self.assertEqual("pending", tools_task["status"])
        self.assertEqual([], tools_task["evidence"])

    def test_malformed_specialist_patch_is_retried_and_failure_is_durable(self):
        valid_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        with (
            patch.object(workspace, "ask_model", side_effect=[
                "not JSON",
                json.dumps({"summary": "Retry with a valid specialist patch", "patch": valid_patch}),
            ]) as ask,
            patch.object(workspace, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)),
        ):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertTrue(result["ok"], result)
        self.assertEqual("completed", result["status"])
        self.assertEqual("tools", result["task_id"])
        self.assertEqual(2, ask.call_count)
        self.assertEqual(2, len(result["attempts"]))
        self.assertIn("valid JSON", result["attempts"][0]["patch_error"])
        self.assertTrue(result["attempts"][1]["validation_ok"])
        self.assertIn("answer = 42", (
            workspace.workspace_for(self.mission) / "worker/src/sample.ts"
        ).read_text(encoding="utf-8"))
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        task = next(item for item in record["tasks"] if item["id"] == "tools")
        self.assertEqual("completed", task["status"])
        self.assertTrue(any(
            item.get("passed") is False and "valid JSON" in item.get("patch_error", "")
            for item in task["evidence"]
        ))
        self.assertTrue(task["evidence"][-1]["passed"])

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


    def test_real_subprocess_validation_fails_then_repairs_and_commits(self):
        first_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        repair_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 42;\n"
            "+export const answer = 43;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 43\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        replies = [
            json.dumps({"summary": "Introduce an intentionally failing candidate", "patch": first_patch}),
            json.dumps({"summary": "Repair candidate after real test failure", "patch": repair_patch}),
        ]
        # Each allowlisted validation stage launches a real child process. The child
        # reads the isolated worktree and exits nonzero until the repair is applied.
        check_code = (
            "from pathlib import Path; import sys; "
            "sys.exit(0 if 'answer = 43' in Path('worker/src/sample.ts').read_text() "
            "and 'answer = 43' in Path('tests/test_specialist_acceptance.py').read_text() else 7)"
        )
        real_checks = {
            name: [[sys.executable, "-c", check_code]]
            for name in ("python_tests", "worker_tests", "android_unit", "android_build")
        }
        real_validate = workspace.validate
        with (
            patch.object(workspace, "ask_model", side_effect=replies),
            patch.object(workspace, "CHECKS", real_checks),
            patch.object(workspace, "validate", side_effect=lambda req, mission: {
                **real_validate(req, mission, _allow_local_execution_for_test=True),
                "attempt_id": "attempt-test-local",
                "receipt_sha256": "c" * 64,
                "workspace_digest": "d" * 64,
            }),
        ):
            result = workspace.execute_next_task({"base_revision": self.base}, self.mission)

        self.assertTrue(result["ok"], result)
        self.assertEqual("completed", result["status"])
        self.assertEqual(2, len(result["attempts"]))
        self.assertFalse(result["attempts"][0]["validation_ok"])
        self.assertTrue(result["attempts"][1]["validation_ok"])
        self.assertTrue(all(item["exit_code"] != 0 for item in result["attempts"][0]["results"]))
        self.assertTrue(all(item["exit_code"] == 0 for item in result["attempts"][1]["results"]))
        target = workspace.workspace_for(self.mission)
        self.assertIn("answer = 43", (target / "worker/src/sample.ts").read_text())
        self.assertEqual("", subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=target, text=True
        ))
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        task = next(item for item in record["tasks"] if item["id"] == "tools")
        self.assertEqual("completed", task["status"])
        self.assertTrue(task["evidence"][-1]["passed"])
        self.assertEqual(result["revision"], task["evidence"][-1]["revision"])
        report = json.loads(workspace.validation_report_path(self.mission).read_text(encoding="utf-8"))
        self.assertEqual(result["revision"], report["revision"])
        self.assertEqual(self.base, report["base_revision"])

    def test_parse_ai_patch_rejects_malformed_response_but_accepts_explicit_noop(self):
        with self.assertRaises(workspace.WorkspaceError):
            workspace.parse_ai_patch("not JSON")
        with self.assertRaises(workspace.WorkspaceError):
            workspace.parse_ai_patch(json.dumps({"summary": "Missing patch field"}))
        self.assertEqual(
            ("No safe change", ""),
            workspace.parse_ai_patch(json.dumps({"summary": "No safe change", "patch": ""})),
        )

    def test_apply_patch_counts_new_untracked_files(self):
        self.mission["max_changed_files"] = 1
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/new.ts b/worker/src/new.ts\n"

            "--- /dev/null\n"
            "+++ b/worker/src/new.ts\n"
            "@@ -0,0 +1,7 @@\n"
            "+export const created = true;\n"
        )
        result = workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertEqual(["worker/src/new.ts"], result["paths"])
        self.assertEqual(1, result["changed_files"])
        self.assertTrue((workspace.workspace_for(self.mission) / "worker/src/new.ts").is_file())


    def test_apply_patch_normalizes_double_escaped_hunk_line_breaks(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
        )
        result = workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertEqual(["worker/src/sample.ts"], result["paths"])
        self.assertIn("answer = 42", (workspace.workspace_for(self.mission) / "worker/src/sample.ts").read_text())

    def test_apply_patch_repairs_missing_file_headers_and_bare_hunk(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "@@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
        )
        result = workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertEqual(["worker/src/sample.ts"], result["paths"])
        target = workspace.workspace_for(self.mission)
        self.assertIn("answer = 42", (target / "worker/src/sample.ts").read_text())

    def test_apply_patch_recounts_inaccurate_model_hunk_line_counts(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1,99 +1,99 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\\n"
        )
        result = workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertEqual(["worker/src/sample.ts"], result["paths"])
        self.assertIn("answer = 42", (workspace.workspace_for(self.mission) / "worker/src/sample.ts").read_text())

    def test_autonomous_empty_repair_after_failed_validation_is_not_success(self):
        base = self.base
        self.mission["id"] = "autonomous-empty-repair"
        self.mission["goal"] = "Exercise failed validation followed by an empty repair response."
        candidate_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 41;\n"
        )
        replies = [
            json.dumps({"summary": "Introduce a candidate that fails the acceptance check", "patch": candidate_patch}),
            json.dumps({"summary": "No safe repair available", "patch": ""}),
        ]
        check_code = (
            "from pathlib import Path; import sys; "
            "sys.exit(0 if 'answer = 42' in Path('worker/src/sample.ts').read_text() else 9)"
        )
        real_checks = {
            name: [[sys.executable, "-c", check_code]]
            for name in ("python_tests", "worker_tests", "android_unit", "android_build")
        }
        with (
            patch.object(workspace, "ask_model", side_effect=replies),
            patch.object(workspace, "CHECKS", real_checks),
        ):
            result = workspace.autonomous_improve({"base_revision": base}, self.mission)

        self.assertFalse(result["ok"])
        self.assertEqual("failed", result["status"])
        self.assertIn("no repair patch", result["error"])
        self.assertEqual(1, len(result["attempts"]))
        self.assertFalse(result["attempts"][0]["validation_ok"])
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        task = next(item for item in record["tasks"] if item["id"] == "implement")
        self.assertEqual("failed", task["status"])
        self.assertFalse(task["evidence"][-1]["passed"])


    def test_malformed_patch_response_is_retried_and_valid_patch_is_verified(self):
        mission = dict(self.mission, id="malformed-patch-retry",
                       goal="Retry a malformed model patch response within the bounded repair budget.")
        valid_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        with (
            patch.object(workspace, "ask_model", side_effect=[
                "not JSON", json.dumps({"summary": "Retry with a valid patch", "patch": valid_patch})
            ]) as ask,
            patch.object(workspace, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)),
        ):
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)

        self.assertTrue(result["ok"], result)
        self.assertEqual(2, ask.call_count)
        self.assertEqual(2, len(result["attempts"]))
        self.assertFalse(result["attempts"][0]["validation_ok"])
        self.assertIn("valid JSON", result["attempts"][0]["patch_error"])
        self.assertTrue(result["attempts"][1]["validation_ok"])
        self.assertIn("answer = 42", (
            workspace.workspace_for(mission) / "worker/src/sample.ts"
        ).read_text(encoding="utf-8"))

    def test_malformed_patch_retries_stop_at_three_attempts(self):
        mission = dict(self.mission, id="malformed-patch-budget",
                       goal="Stop malformed model patch retries at the fixed attempt budget.")
        with patch.object(workspace, "ask_model", return_value="not JSON") as ask:
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)

        self.assertFalse(result["ok"])
        self.assertEqual(3, ask.call_count)
        self.assertEqual(3, len(result["attempts"]))
        self.assertTrue(all(item.get("patch_error") for item in result["attempts"]))
        record = workspace._LEDGER.load_mission(mission["id"], workspace.MISSION_LEDGER_ROOT)
        task = next(item for item in record["tasks"] if item["id"] == "implement")
        self.assertEqual("failed", task["status"])
        self.assertFalse(task["evidence"][-1]["passed"])


    def test_run_mission_advances_only_within_the_configured_batch_budget(self):
        next_task = {"id": "brain", "title": "Implement Brain"}
        results = [
            {"ok": True, "status": "completed", "task_id": "repo_intelligence",
             "next_task": {"id": "tools"}, "indexed_files": 10},
            {"ok": True, "status": "completed", "task_id": "tools",
             "revision": "a" * 40, "changed_files": ["worker/src/sample.ts"],
             "attempts": [{"attempt": 1, "validation_ok": True}], "next_task": next_task},
        ]
        with patch.object(workspace, "execute_next_task", side_effect=results) as execute:
            result = workspace.run_mission(
                {"base_revision": self.base, "max_tasks": 2}, self.mission
            )

        self.assertTrue(result["ok"])
        self.assertEqual("paused", result["status"])
        self.assertEqual(2, result["completed_in_batch"])
        self.assertEqual("brain", result["next_task"]["id"])
        self.assertEqual(2, execute.call_count)
        self.assertTrue(all(call.args[0]["base_revision"] == self.base for call in execute.call_args_list))

    def test_run_mission_resumes_durable_ledger_after_executor_reload(self):
        first_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        with (
            patch.object(workspace, "ask_model", return_value=json.dumps({
                "summary": "Complete the tools specialist fixture", "patch": first_patch,
            })),
            patch.object(workspace, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)),
        ):
            first = workspace.run_mission(
                {"base_revision": self.base, "max_tasks": 1}, self.mission
            )

        self.assertTrue(first["ok"], first)
        self.assertEqual("paused", first["status"])
        self.assertEqual("tools", first["progress"][0]["task_id"])
        self.assertEqual("brain", first["next_task"]["id"])
        original_record = workspace._LEDGER.load_mission(
            self.mission["id"], workspace.MISSION_LEDGER_ROOT
        )
        original_tools = next(item for item in original_record["tasks"] if item["id"] == "tools")
        original_attempts = original_tools["attempts"]
        original_evidence = list(original_tools["evidence"])
        original_checkpoint = dict(original_tools["checkpoint"])
        self.assertEqual("completed", original_tools["status"])
        self.assertEqual(first["progress"][0]["revision"], subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=workspace.workspace_for(self.mission), text=True
        ).strip())

        # Load a fresh module instance against the same on-disk ledger and worktree,
        # simulating a Termux process restart between bounded invocations.
        restarted_spec = importlib.util.spec_from_file_location(
            "jarvis_workspace_executor_restarted", MODULE_PATH
        )
        restarted = importlib.util.module_from_spec(restarted_spec)
        restarted_spec.loader.exec_module(restarted)
        second_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 42;\n"
            "+export const answer = 43;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 43\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        with (
            patch.object(restarted, "ROOT", self.root),
            patch.object(restarted, "WORKSPACES", self.workspaces),
            patch.object(restarted, "MISSION_LEDGER_ROOT", self.workspaces / "ledger"),
            patch.object(restarted, "ask_model", return_value=json.dumps({
                "summary": "Complete the brain specialist fixture", "patch": second_patch,
            })),
            patch.object(restarted, "validate", side_effect=lambda _request, active_mission: passing_validation(active_mission)),
        ):
            resumed_record = restarted._LEDGER.load_mission(
                self.mission["id"], restarted.MISSION_LEDGER_ROOT
            )
            resumed_tools = next(item for item in resumed_record["tasks"] if item["id"] == "tools")
            self.assertEqual("completed", resumed_tools["status"])
            resumed = restarted.run_mission(
                {"base_revision": self.base, "max_tasks": 1}, self.mission
            )

        self.assertTrue(resumed["ok"], resumed)
        self.assertEqual("paused", resumed["status"])
        self.assertEqual("brain", resumed["progress"][0]["task_id"])
        final_record = restarted._LEDGER.load_mission(
            self.mission["id"], self.workspaces / "ledger"
        )
        final_tools = next(item for item in final_record["tasks"] if item["id"] == "tools")
        final_brain = next(item for item in final_record["tasks"] if item["id"] == "brain")
        self.assertEqual("completed", final_tools["status"])
        self.assertEqual(original_attempts, final_tools["attempts"])
        self.assertEqual(original_evidence, final_tools["evidence"])
        self.assertEqual(original_checkpoint, final_tools["checkpoint"])
        self.assertEqual("completed", final_brain["status"])
        self.assertEqual(
            "export const answer = 43;",
            (self.workspaces / self.mission["id"] / "worker/src/sample.ts")
            .read_text(encoding="utf-8").strip(),
        )
        self.assertEqual(self.base, final_tools["checkpoint"]["base_revision"])

    def test_run_mission_stops_immediately_on_a_failed_specialist(self):
        results = [
            {"ok": True, "status": "completed", "task_id": "repo_intelligence",
             "next_task": {"id": "tools"}},
            {"ok": False, "status": "failed", "task_id": "tools",
             "error": "validation failed", "next_task": {"id": "brain"}},
        ]
        with patch.object(workspace, "execute_next_task", side_effect=results) as execute:
            result = workspace.run_mission(
                {"base_revision": self.base, "max_tasks": 2}, self.mission
            )

        self.assertFalse(result["ok"])
        self.assertEqual("failed", result["status"])
        self.assertEqual(1, result["completed_in_batch"])
        self.assertEqual("tools", result["progress"][-1]["task_id"])
        self.assertEqual(2, execute.call_count)
        self.assertEqual("validation failed", result["error"])

    def test_run_mission_reports_complete_only_when_no_ready_task_remains(self):
        completed = {
            "ok": True, "status": "completed", "task_id": "improvement",
            "revision": "b" * 40, "changed_files": ["worker/src/sample.ts"],
            "attempts": [{"attempt": 1, "validation_ok": True}], "next_task": None,
        }
        with patch.object(workspace, "execute_next_task", return_value=completed) as execute:
            result = workspace.run_mission(
                {"base_revision": self.base, "max_tasks": 1}, self.mission
            )

        self.assertTrue(result["ok"])
        self.assertEqual("completed", result["status"])
        self.assertIsNone(result["next_task"])
        self.assertEqual(1, execute.call_count)

    def test_run_mission_rejects_unbounded_task_budgets(self):
        for value in (0, 3, 4, True, "2"):
            with self.subTest(value=value):
                with self.assertRaises(workspace.WorkspaceError):
                    workspace.run_mission(
                        {"base_revision": self.base, "max_tasks": value}, self.mission
                    )


    def test_evaluator_selected_specialist_is_dispatched_to_real_executor(self):
        ledger_root = self.workspaces / "dispatch-ledger"
        ledger_root.mkdir(parents=True, exist_ok=True)
        with patch.object(workspace, "MISSION_LEDGER_ROOT", ledger_root):
            root_index = ledger_root / "approved-roadmap.repository-index.json"
            root_index.write_text('{"summary":{"indexed_files":3},"files":[]}', encoding="utf-8")
            mission = {
                "id": "approved-roadmap",
                "allowed_paths": ["scripts", "tests", "worker/src"],
                "max_changed_files": 3,
                "max_build_minutes": 4,
            }
            root_record = {
                "authorization": {
                    "allowed_paths": mission["allowed_paths"],
                    "max_changed_files": 3,
                    "max_build_minutes": 4,
                },
                "tasks": [{
                    "id": "brain",
                    "title": "Implement AI Brain and conversational orchestration",
                }],
            }
            decision = {
                "objective": "Repair Brain routing evidence gap",
                "selected": {"target_id": "brain", "target": "AI Brain", "reasons": ["failed routing test"]},
            }
            execution = {
                "ok": True, "status": "completed", "task_id": "implement",
                "revision": "b" * 40, "changed_files": ["worker/src/brain.ts"],
                "attempts": [{"attempt": 1, "validation_ok": True}],
                "evidence": "validated isolated specialist implementation",
            }
            with (
                patch.object(workspace._LEDGER, "create_mission") as create_mission,
                patch.object(workspace, "execute_next_task", return_value=execution) as execute,
            ):
                result = workspace._execute_evaluated_specialist_cycle(
                    {"base_revision": self.base}, mission, root_record, decision,
                    "approved-roadmap-c1", self.base,
                )

            self.assertTrue(result["ok"], result)
            self.assertEqual("brain", result["specialist_target_id"])
            self.assertEqual("completed", result["status"])
            create_mission.assert_called_once()
            created = create_mission.call_args
            self.assertEqual("approved-roadmap-c1", created.args[0])
            self.assertTrue(created.kwargs["approved_by_user"])
            self.assertEqual(root_record["authorization"], created.kwargs["authorization"])
            execute.assert_called_once()
            self.assertEqual("approved-roadmap-c1", execute.call_args.args[1]["id"])
            self.assertEqual(decision, execute.call_args.args[1]["evaluation_decision"])
            self.assertTrue((ledger_root / "approved-roadmap-c1.repository-index.json").is_file())


    def test_evaluator_dispatches_real_specialist_change_with_subprocess_validation_and_durable_evidence(self):
        # Complete the prerequisite chain with explicit evidence, then leave Brain
        # failed so the deterministic evaluator must select it over weaker gaps.
        while True:
            record = workspace._LEDGER.load_mission(
                self.mission["id"], workspace.MISSION_LEDGER_ROOT
            )
            task = workspace._LEDGER.next_ready_task(record)
            if task is None:
                self.fail("Expected the Brain specialist to become dependency-ready.")
            if task["id"] == "brain":
                record = workspace._LEDGER.transition_task(
                    self.mission["id"], "brain", "running",
                    expected_revision=record["revision"],
                    root=workspace.MISSION_LEDGER_ROOT,
                )
                workspace._LEDGER.transition_task(
                    self.mission["id"], "brain", "failed",
                    expected_revision=record["revision"],
                    evidence={"passed": False, "reason": "fixture reproduces missing Brain acceptance evidence"},
                    root=workspace.MISSION_LEDGER_ROOT,
                )
                break
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"],
                root=workspace.MISSION_LEDGER_ROOT,
            )
            workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"],
                evidence={"passed": True, "checks": [{"name": "prerequisite", "passed": True}]},
                root=workspace.MISSION_LEDGER_ROOT,
            )

        # Memory is an independent, dependency-ready specialist after Tools.
        # Keep it failed too so the next evaluator pass has a second real target.
        record = workspace._LEDGER.load_mission(
            self.mission["id"], workspace.MISSION_LEDGER_ROOT
        )
        record = workspace._LEDGER.transition_task(
            self.mission["id"], "memory", "running",
            expected_revision=record["revision"],
            root=workspace.MISSION_LEDGER_ROOT,
        )
        workspace._LEDGER.transition_task(
            self.mission["id"], "memory", "failed",
            expected_revision=record["revision"],
            evidence={"passed": False, "reason": "fixture reproduces missing Memory acceptance evidence"},
            root=workspace.MISSION_LEDGER_ROOT,
        )

        # The repair executor must consume the same bounded, secret-filtered index
        # and authorization scope as the approved standing mission.
        workspace._persist_repository_index(self.mission["id"], {
            "schema_version": 1,
            "files": [{"path": "worker/src/sample.ts", "summary": "Existing sample module"}],
        })
        workspace._save_continuous_state(self.mission["id"], {
            "schema_version": 1,
            "cycle_count": 0,
            "improvement_count": 0,
            "current_cycle_id": None,
            "latest_revision": self.base,
            "last_cycle_completed_at_ms": 0,
        })

        first_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 1\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        repair_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 42;\n"
            "+export const answer = 43;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 42\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 43\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        replies = [
            json.dumps({"summary": "Candidate Brain improvement", "patch": first_patch}),
            json.dumps({"summary": "Repair after measured acceptance failure", "patch": repair_patch}),
        ]
        check_code = (
            "from pathlib import Path; import sys; "
            "sys.exit(0 if 'answer = 43' in Path('worker/src/sample.ts').read_text() else 7)"
        )
        real_checks = {
            name: [[sys.executable, "-c", check_code]]
            for name in ("python_tests", "worker_tests", "android_unit", "android_build")
        }

        real_validate = workspace.validate
        with (
            patch.object(workspace, "ask_model", side_effect=replies) as ask,
            patch.object(workspace, "CHECKS", real_checks),
            patch.object(workspace, "validate", side_effect=lambda req, mission: {
                **real_validate(req, mission, _allow_local_execution_for_test=True),
                "attempt_id": "attempt-test-local",
                "receipt_sha256": "c" * 64,
                "workspace_digest": "d" * 64,
            }),
        ):
            result = workspace._run_continuous_improvement_cycle(
                {"base_revision": self.base}, self.mission
            )

        self.assertTrue(result["ok"], result)
        self.assertEqual("paused", result["status"])
        self.assertEqual("brain", result["evaluation"]["selected_target"])
        self.assertEqual(1, result["verified_improvement_count"])
        self.assertEqual(2, ask.call_count)

        state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual(1, state["cycle_count"])
        self.assertEqual(1, state["improvement_count"])
        self.assertIsNone(state["current_cycle_id"])
        self.assertEqual("improved", state["cycle_history"][-1]["outcome"])
        self.assertEqual("brain", state["cycle_history"][-1]["target_id"])
        self.assertNotEqual(self.base, state["latest_revision"])

        # Verify the real continuous loop persisted all three engine hand-offs.
        handoffs = state.get("last_engine_handoffs")
        self.assertIsInstance(handoffs, dict)
        self.assertEqual("brain", handoffs["evaluation"]["target_id"])
        self.assertEqual("identified", handoffs["capability_growth"]["status"])
        self.assertEqual("candidate_proposed", handoffs["capability_growth"]["candidate_state"])
        self.assertTrue(handoffs["self_improvement"]["validated_execution"])
        self.assertEqual(state["latest_revision"], handoffs["self_improvement"]["revision"])
        self.assertFalse(handoffs["capability_growth"]["permissions_granted"])

        # A validated patch becomes a digest-pinned proposed capability, but is
        # not promoted or activated merely because implementation tests passed.
        growth_engine, _trust_status = workspace._build_capability_growth_engine()
        candidates = growth_engine.list_records()
        self.assertEqual(1, len(candidates))
        self.assertEqual("proposed", candidates[0]["status"])
        self.assertRegex(candidates[0]["artifact_sha256"], r"^[0-9a-f]{64}$")
        self.assertIsNone(candidates[0]["validation"])
        self.assertEqual("candidate_proposed", growth_engine.list_gaps()[0]["status"])

        cycle_id = self.mission["id"] + "-c1"
        cycle_record = workspace._LEDGER.load_mission(
            cycle_id, workspace.MISSION_LEDGER_ROOT
        )
        cycle_task = next(item for item in cycle_record["tasks"] if item["id"] == "implement")
        self.assertEqual("completed", cycle_task["status"])
        self.assertTrue(cycle_task["evidence"][-1]["passed"])
        self.assertEqual(state["latest_revision"], cycle_task["evidence"][-1]["revision"])
        self.assertEqual(
            self.mission["allowed_paths"],
            cycle_record["authorization"]["allowed_paths"],
        )
        self.assertEqual(
            self.mission["max_changed_files"],
            cycle_record["authorization"]["max_changed_files"],
        )

        target = workspace.workspace_for(dict(self.mission, id=cycle_id))
        self.assertIn("answer = 43", (target / "worker/src/sample.ts").read_text())
        report = json.loads(
            workspace.validation_report_path(dict(self.mission, id=cycle_id)).read_text()
        )
        self.assertEqual(state["latest_revision"], report["revision"])
        self.assertTrue(all(item["exit_code"] == 0 for item in report["results"]))
        self.assertEqual("", subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=target, text=True
        ))

        # A second evaluator/executor cycle must rotate to Memory, start from
        # Brain's verified revision, and persist a separate acceptance record.
        second_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 43;\n"
            "+export const answer = 44;\n"
            "diff --git a/tests/test_specialist_acceptance.py b/tests/test_specialist_acceptance.py\n"
            "--- a/tests/test_specialist_acceptance.py\n"
            "+++ b/tests/test_specialist_acceptance.py\n"
            "@@ -1,2 +1,2 @@\n"
            "-def test_specialist_output_matches_implementation():\n"
            "-    assert \"answer = 43\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
            "+def test_specialist_output_matches_implementation():\n"
            "+    assert \"answer = 44\" in open(\"worker/src/sample.ts\", encoding=\"utf-8\").read()\n"
        )
        second_check_code = (
            "from pathlib import Path; import sys; "
            "sys.exit(0 if 'answer = 44' in Path('worker/src/sample.ts').read_text() else 7)"
        )
        second_checks = {
            name: [[sys.executable, "-c", second_check_code]]
            for name in ("python_tests", "worker_tests", "android_unit", "android_build")
        }
        with (
            patch.object(workspace, "ask_model", return_value=json.dumps({
                "summary": "Verified Memory specialist follow-up", "patch": second_patch
            })) as second_ask,
            patch.object(workspace, "CHECKS", second_checks),
            patch.object(workspace, "MIN_CONTINUOUS_CYCLE_INTERVAL_MS", 0),
            patch.object(workspace, "validate", side_effect=lambda req, mission: {
                **real_validate(req, mission, _allow_local_execution_for_test=True),
                "attempt_id": "attempt-test-local",
                "receipt_sha256": "c" * 64,
                "workspace_digest": "d" * 64,
            }),
        ):
            second = workspace._run_continuous_improvement_cycle(
                {"base_revision": state["latest_revision"]}, self.mission
            )

        self.assertTrue(second["ok"], second)
        self.assertEqual("memory", second["evaluation"]["selected_target"])
        self.assertEqual(2, second["continuous_cycle"])
        self.assertEqual(2, second["verified_improvement_count"])
        second_ask.assert_called_once()

        final_state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual(["brain", "memory"], [
            item["target_id"] for item in final_state["cycle_history"][-2:]
        ])
        self.assertTrue(all(item["outcome"] == "improved"
                            for item in final_state["cycle_history"][-2:]))
        self.assertNotEqual(state["latest_revision"], final_state["latest_revision"])

        second_cycle_id = self.mission["id"] + "-c2"
        second_cycle = workspace._LEDGER.load_mission(
            second_cycle_id, workspace.MISSION_LEDGER_ROOT
        )
        second_task = next(item for item in second_cycle["tasks"] if item["id"] == "implement")
        self.assertEqual("completed", second_task["status"])
        self.assertTrue(second_task["evidence"][-1]["passed"])
        self.assertEqual(final_state["latest_revision"], second_task["evidence"][-1]["revision"])
        self.assertIn("specialist memory", second_task["title"].lower())
        self.assertEqual(
            self.mission["allowed_paths"],
            second_cycle["authorization"]["allowed_paths"],
        )
        second_target = workspace.workspace_for(dict(self.mission, id=second_cycle_id))
        self.assertIn("answer = 44", (second_target / "worker/src/sample.ts").read_text())
        second_report = json.loads(
            workspace.validation_report_path(dict(self.mission, id=second_cycle_id)).read_text()
        )
        self.assertEqual(final_state["latest_revision"], second_report["revision"])
        self.assertTrue(all(item["exit_code"] == 0 for item in second_report["results"]))
        self.assertEqual("", subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=second_target, text=True
        ))


if __name__ == "__main__":
    unittest.main()
