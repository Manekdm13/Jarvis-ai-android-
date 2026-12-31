import json
import hashlib
import os
import importlib.util
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_workspace", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


def validated_file_hashes(mission):
    target = workspace.workspace_for(mission)
    changed = set(
        workspace.git(target, "diff", "--name-only", "HEAD").splitlines()
        + workspace.git(target, "ls-files", "--others", "--exclude-standard").splitlines()
    )
    result = {}
    for relative in sorted(changed):
        path = target / relative
        if path.is_symlink() or not path.is_file():
            raise AssertionError("Validation fixture contains a non-regular changed file.")
        result[relative] = hashlib.sha256(path.read_bytes()).hexdigest()
    return result


def successful_validation(mission, *, attempt_id, receipt_sha256, workspace_digest, results):
    return {
        "ok": True,
        "results": results,
        "attempt_id": attempt_id,
        "receipt_sha256": receipt_sha256,
        "workspace_digest": workspace_digest,
        "workspace_file_sha256": validated_file_hashes(mission),
    }


class SelfImprovementWorkspaceTests(unittest.TestCase):
    def test_worker_specialist_test_uses_the_pinned_node_24_guest_argv(self):
        command = workspace.CHECKS["worker_specialist_tests"][0]
        self.assertEqual(
            ["/usr/bin/node", "--jitless", "--no-expose-wasm", "--test",
             "worker/test/specialist_execution.integration.test.mjs"],
            command,
        )
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS tests"], cwd=self.root, check=True)
        (self.root / "worker" / "src").mkdir(parents=True)
        (self.root / "worker" / "src" / "sample.ts").write_text("export const answer = 1;\n")
        (self.root / "tests").mkdir()
        (self.root / "tests" / "test_existing.py").write_text("def test_existing():\n    assert True\n")
        self.outside = Path(self.temp.name) / "outside.txt"
        self.outside.write_text("do not modify\n")
        (self.root / "worker" / "src" / "linked.ts").symlink_to(self.outside)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=self.root, check=True)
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
            "id": "test-mission",
            "approved_by_user": True,
            "created_at_ms": now - 1000,
            "expires_at_ms": now + 3_600_000,
            "max_changed_files": 2,
            "max_build_minutes": 1,
            "allowed_paths": ["worker/src", "tests"],
        }

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def test_owner_execution_approval_can_be_attached_to_persisted_mission(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
            authorization={
                "allowed_paths": self.mission["allowed_paths"],
                "max_changed_files": self.mission["max_changed_files"],
                "max_build_minutes": self.mission["max_build_minutes"],
            },
        )
        now = int(time.time() * 1000)
        task_id = record["tasks"][0]["id"]
        approval = {
            "schema_version": 1, "owner_id": "owner-1", "mission_id": self.mission["id"],
            "attempt_id": "attempt-approval-001", "task_id": task_id,
            "workspace_digest": "a" * 64, "fencing_token": "b" * 64,
            "command_profile": "python-tests", "allowed_paths": ["worker/src", "tests"],
            "resource_limits": {
                "cpu_millis": 1000, "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024, "pids": 32,
                "wall_clock_ms": 60000, "output_bytes": 65536,
            },
            "network_policy": "deny_all", "issued_at_ms": now,
            "expires_at_ms": now + 120000, "signing_key_id": "owner-key-1",
            "signature": "detached-owner-signature",
        }
        result = workspace.attach_execution_approval_operation(
            {"execution_approval": approval, "expected_mission_revision": record["revision"]},
            self.mission,
        )
        persisted = workspace._LEDGER.load_mission(
            self.mission["id"], workspace.MISSION_LEDGER_ROOT
        )
        self.assertTrue(result["ok"])
        self.assertEqual(2, result["mission_revision"])
        self.assertEqual(approval, persisted["execution_approval"])
        self.assertEqual("execution_approval_attached", persisted["history"][-1]["event"])

    def test_execution_approval_cannot_widen_mission_paths(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
            authorization={
                "allowed_paths": self.mission["allowed_paths"],
                "max_changed_files": self.mission["max_changed_files"],
                "max_build_minutes": self.mission["max_build_minutes"],
            },
        )
        now = int(time.time() * 1000)
        approval = {
            "schema_version": 1, "owner_id": "owner-1", "mission_id": self.mission["id"],
            "attempt_id": "attempt-approval-002", "task_id": record["tasks"][0]["id"],
            "workspace_digest": "a" * 64, "fencing_token": "c" * 64,
            "command_profile": "python-tests", "allowed_paths": ["worker/src", "tests", "app"],
            "resource_limits": {
                "cpu_millis": 1000, "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024, "pids": 32,
                "wall_clock_ms": 60000, "output_bytes": 65536,
            },
            "network_policy": "deny_all", "issued_at_ms": now,
            "expires_at_ms": now + 120000, "signing_key_id": "owner-key-1",
            "signature": "detached-owner-signature",
        }
        with self.assertRaises(workspace.WorkspaceError):
            workspace.attach_execution_approval_operation(
                {"execution_approval": approval, "expected_mission_revision": record["revision"]},
                self.mission,
            )
        persisted = workspace._LEDGER.load_mission(
            self.mission["id"], workspace.MISSION_LEDGER_ROOT
        )
        self.assertNotIn("execution_approval", persisted)

    def test_standing_authorization_resumes_only_from_persisted_approved_ledger(self):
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
        expired = dict(self.mission, standing_authorization=True,
                       expires_at_ms=self.mission["created_at_ms"])
        validated = workspace.validate_mission({"mission": expired})
        self.assertTrue(validated["standing_authorization"])

        for widened in (
            dict(expired, allowed_paths=["**"]),
            dict(expired, max_changed_files=500),
            dict(expired, max_build_minutes=240),
        ):
            with self.subTest(widened=widened):
                with self.assertRaises(workspace.WorkspaceError):
                    workspace.validate_mission({"mission": widened})

        unpersisted = dict(expired, id="not-yet-approved")
        with self.assertRaises(workspace.WorkspaceError):
            workspace.validate_mission({"mission": unpersisted})

    def test_completed_specialist_roadmap_enters_repeating_improvement_cycles(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence={"passed": True, "fixture": True},
            )
        self.assertEqual("completed", record["status"])
        workspace.ensure_worktree(self.mission, self.base)
        revisions = ["a" * 40, "b" * 40]
        replies = [
            {"ok": True, "status": "no_change", "revision": revisions[0], "changed_files": []},
            {"ok": True, "status": "completed", "revision": revisions[1],
             "changed_files": ["worker/src/verified_improvement.ts"],
             "validation_attempt_id": "attempt-test-cycle-002",
             "validation_receipt_sha256": "c" * 64,
             "validation_workspace_digest": "d" * 64,
             "validation_file_sha256": {"worker/src/verified_improvement.ts": "1" * 64}},
        ]
        with patch.object(workspace, "autonomous_improve", side_effect=replies) as improve:
            first = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
            state_after_first = workspace._load_continuous_state(self.mission["id"])
            state_after_first["last_cycle_completed_at_ms"] = (
                int(time.time() * 1000) - workspace.MIN_CONTINUOUS_CYCLE_INTERVAL_MS - 1000
            )
            workspace._save_continuous_state(self.mission["id"], state_after_first)
            second = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
        self.assertEqual("paused", first["status"])
        self.assertEqual("continuous_improvement_cycle", first["next_task"]["id"])
        self.assertEqual("paused", second["status"])
        self.assertEqual("evaluated_no_change", first["progress"][0]["status"])
        self.assertEqual("improved", second["progress"][0]["status"])
        self.assertEqual(1, second["verified_improvement_count"])
        self.assertEqual(2, improve.call_count)
        self.assertEqual("test-mission-c1", improve.call_args_list[0].args[1]["id"])
        self.assertEqual("test-mission-c2", improve.call_args_list[1].args[1]["id"])
        self.assertEqual(self.base, improve.call_args_list[0].args[0]["base_revision"])
        self.assertEqual(revisions[0], improve.call_args_list[1].args[0]["base_revision"])
        state = json.loads((workspace.MISSION_LEDGER_ROOT / "test-mission.continuous.json").read_text())
        self.assertEqual(2, state["cycle_count"])
        self.assertEqual(1, state["improvement_count"])
        self.assertEqual(revisions[1], state["latest_revision"])
        self.assertIsNone(state["current_cycle_id"])

    def test_continuous_improvement_cycle_respects_resource_cooldown(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence={"passed": True},
            )
        workspace.ensure_worktree(self.mission, self.base)
        workspace._save_continuous_state(self.mission["id"], {
            "schema_version": 1, "cycle_count": 1, "current_cycle_id": None,
            "latest_revision": self.base, "last_cycle_completed_at_ms": int(time.time() * 1000),
        })
        with patch.object(workspace, "autonomous_improve") as improve:
            result = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual("paused", result["status"])
        self.assertEqual(0, result["completed_in_batch"])
        self.assertGreater(result["next_cycle_at_ms"], int(time.time() * 1000))
        improve.assert_not_called()

    def test_completed_cycle_checkpoint_recovers_latest_revision_after_restart(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence={"passed": True},
            )
        workspace.ensure_worktree(self.mission, self.base)
        first_revision = "c" * 40
        cycle_id = "test-mission-c1"
        cycle = workspace._LEDGER.create_mission(
            cycle_id, "recover interrupted continuous improvement",
            [{"id": "implement", "title": "Evaluate and improve one capability"}],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        cycle = workspace._LEDGER.transition_task(
            cycle_id, "implement", "running", expected_revision=cycle["revision"],
            root=workspace.MISSION_LEDGER_ROOT,
        )
        workspace._LEDGER.transition_task(
            cycle_id, "implement", "completed", expected_revision=cycle["revision"],
            checkpoint={"phase": "no_change", "base_revision": first_revision},
            evidence={"passed": True}, root=workspace.MISSION_LEDGER_ROOT,
        )
        completed_cycle = workspace._LEDGER.load_mission(cycle_id, workspace.MISSION_LEDGER_ROOT)
        completed_cycle["tasks"][0]["updated_at_ms"] = (
            int(time.time() * 1000) - workspace.MIN_CONTINUOUS_CYCLE_INTERVAL_MS - 1000
        )
        workspace._LEDGER._write_atomic(
            workspace.MISSION_LEDGER_ROOT / (cycle_id + ".json"), completed_cycle
        )
        workspace._save_continuous_state(self.mission["id"], {
            "schema_version": 1, "cycle_count": 0, "current_cycle_id": cycle_id,
            "latest_revision": self.base,
        })
        with patch.object(workspace, "autonomous_improve", return_value={
            "ok": True, "status": "no_change", "revision": first_revision, "changed_files": [],
        }) as improve:
            result = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
        self.assertEqual("paused", result["status"])
        self.assertEqual("test-mission-c2", improve.call_args.args[1]["id"])
        self.assertEqual(first_revision, improve.call_args.args[0]["base_revision"])
        recovered_state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual(2, recovered_state["cycle_count"])
        self.assertEqual(0, recovered_state["improvement_count"])

    def test_start_or_resume_creates_21_specialist_dag_then_runs_bounded_batch(self):
        expected = {"ok": True, "status": "paused", "completed_in_batch": 2,
                    "next_task": {"id": "brain"}, "evidence": "two tasks verified"}
        with patch.object(workspace, "run_mission", return_value=expected) as run_mission:
            result = workspace.start_or_resume_mission(
                {"base_revision": self.base, "max_tasks": 2}, self.mission
            )
        self.assertTrue(result["ok"])
        self.assertEqual("start_or_resume_mission", result["operation"])
        self.assertTrue(result["standing_authorization"])
        self.assertEqual(22, len(workspace._LEDGER.load_mission(
            self.mission["id"], workspace.MISSION_LEDGER_ROOT
        )["tasks"]))
        run_mission.assert_called_once()

    def test_mission_requires_explicit_approval(self):
        request = {"mission": {**self.mission, "approved_by_user": False}}
        with self.assertRaises(workspace.WorkspaceError):
            workspace.validate_mission(request)

    def test_mission_requires_expiry_after_creation(self):
        request = {"mission": {**self.mission, "expires_at_ms": self.mission["created_at_ms"]}}
        with self.assertRaises(workspace.WorkspaceError):
            workspace.validate_mission(request)

    def test_path_scope_rejects_traversal_and_credentials(self):
        self.assertTrue(workspace.allowed_path("worker/src/sample.ts", ["worker/src"]))
        self.assertFalse(workspace.allowed_path("../.env", ["worker"]))
        self.assertFalse(workspace.allowed_path("worker/src/credentials.json", ["worker/src"]))

    def test_inspect_creates_separate_worktree_and_branch(self):
        result = workspace.inspect({"base_revision": self.base}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual(self.base, result["revision"])
        self.assertTrue(Path(result["workspace"]).is_dir())
        self.assertNotEqual(self.root, Path(result["workspace"]))

    def test_interrupted_mission_resumes_existing_worktree_and_records_attempt(self):
        target, branch = workspace.ensure_worktree(self.mission, self.base)
        first = workspace.ledger_start(self.mission, self.base, branch)
        self.assertEqual(1, first["tasks"][0]["attempts"])
        retained = target / "worker" / "src" / "interrupted.ts"
        retained.write_text("export const checkpoint = true;\n")
        resumed_target, resumed_branch = workspace.ensure_worktree(self.mission, self.base)
        self.assertEqual(target, resumed_target)
        self.assertEqual(branch, resumed_branch)
        self.assertTrue(retained.is_file())
        second = workspace.ledger_start(self.mission, self.base, branch)
        self.assertEqual(2, second["tasks"][0]["attempts"])
        self.assertEqual("running", second["tasks"][0]["status"])
        self.assertEqual("previous process ended before mission completion",
                         second["tasks"][0]["checkpoint"]["resume_reason"])
        self.assertTrue(retained.is_file())

    def test_executor_completes_repository_intelligence_and_persists_index(self):
        plan = workspace._ROADMAP.build_mission_plan()
        workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        result = workspace.execute_next_task({"base_revision": self.base}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual("repo_intelligence", result["task_id"])
        self.assertEqual("completed", result["status"])
        self.assertEqual("tools", result["next_task"]["id"])
        index_path = workspace.MISSION_LEDGER_ROOT / (self.mission["id"] + ".repository-index.json")
        self.assertTrue(index_path.is_file())
        self.assertEqual(0o600, index_path.stat().st_mode & 0o777)
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        self.assertEqual("completed", record["tasks"][0]["status"])
        self.assertEqual("pending", record["tasks"][1]["status"])

    def test_executor_recovers_an_interrupted_running_task(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        workspace._LEDGER.transition_task(
            self.mission["id"], "repo_intelligence", "running",
            expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
        )
        result = workspace.execute_next_task({"base_revision": self.base}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual("repo_intelligence", result["task_id"])
        record = workspace._LEDGER.load_mission(self.mission["id"], workspace.MISSION_LEDGER_ROOT)
        self.assertEqual("completed", record["tasks"][0]["status"])
        self.assertEqual(2, record["tasks"][0]["attempts"])

    def test_patch_applies_only_inside_approved_path(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "index 3b18e512..00000000 100644\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            "+export const answer = 42;\n"
        )
        result = workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual(["worker/src/sample.ts"], result["paths"])
        text = (workspace.workspace_for(self.mission) / "worker/src/sample.ts").read_text()
        self.assertIn("42", text)

    def test_multifile_patch_normalizes_prefixed_separator_and_missing_final_newline(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        workspace.inspect({"base_revision": self.base}, mission)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 42;\n"
            " diff --git a/tests/test_sample.py b/tests/test_sample.py\n"
            "--- /dev/null\n+++ b/tests/test_sample.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+from pathlib import Path\n"
            "+assert '42' in Path('worker/src/sample.ts').read_text()"
        )
        result = workspace.apply_patch({"patch": patch_text}, mission)
        self.assertTrue(result["ok"], result)
        self.assertEqual(["tests/test_sample.py", "worker/src/sample.ts"], result["paths"])
        target = workspace.workspace_for(mission)
        self.assertIn("42", (target / "worker/src/sample.ts").read_text())
        self.assertTrue((target / "tests/test_sample.py").is_file())
    def test_patch_outside_scope_is_rejected(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/README.md b/README.md\n"
            "--- a/README.md\n+++ b/README.md\n"
            "@@ -1 +1 @@\n-old\n+new\n"
        )
        with self.assertRaises(workspace.WorkspaceError):
            workspace.apply_patch({"patch": patch_text}, self.mission)

    def test_patch_cannot_write_through_repository_symlink(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        patch_text = (
            "diff --git a/worker/src/linked.ts b/worker/src/linked.ts\n"
            "--- a/worker/src/linked.ts\n+++ b/worker/src/linked.ts\n"
            "@@ -1 +1 @@\n-do not modify\n+modified\n"
        )
        with self.assertRaises(workspace.WorkspaceError):
            workspace.apply_patch({"patch": patch_text}, self.mission)
        self.assertEqual("do not modify\n", self.outside.read_text())

    def test_validation_rejects_arbitrary_commands(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        with self.assertRaises(workspace.WorkspaceError):
            workspace.validate({"checks": ["rm -rf /"]}, self.mission)


    def test_ai_patch_parser_accepts_only_unified_patch(self):
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 7;\n"
        )
        import json
        summary, parsed = workspace.parse_ai_patch(json.dumps({"summary": "Fix sample", "patch": patch_text}))
        self.assertEqual("Fix sample", summary)
        self.assertEqual(patch_text, parsed)
        fenced = "Here is the requested patch:\\n```json\\n" + json.dumps({"summary": "Fix sample", "patch": patch_text}) + "\\n```"
        self.assertEqual(("Fix sample", patch_text), workspace.parse_ai_patch(fenced))
        with self.assertRaises(workspace.WorkspaceError):
            workspace.parse_ai_patch(json.dumps({"summary": "bad", "patch": "not a diff"}))

    def test_ai_patch_parser_rejects_oversized_response_before_json_extraction(self):
        oversized = json.dumps({"summary": "No change", "patch": ""}) + (" " * 24000)
        with self.assertRaisesRegex(workspace.WorkspaceError, "24 KiB"):
            workspace.parse_ai_patch(oversized)

    def test_model_context_redacts_credentials_and_omits_protected_files(self):
        secret = "ghp_" + "A" * 32
        (self.root / "worker" / "src" / "config.ts").write_text('const API_TOKEN = "' + secret + '";\n')
        (self.root / "worker" / "src" / "credentials.json").write_text('{"token":"' + secret + '"}\n')
        large_source = "const START_OF_CORE_FILE = true;\n" + ("// bounded context fixture\n" * 1500) + "const END_OF_CORE_FILE = true;\n"
        (self.root / "worker" / "src" / "index.ts").write_text(large_source)
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "add test fixtures"], cwd=self.root, check=True)
        context = workspace.model_context(self.root, self.mission)
        self.assertNotIn(secret, context)
        self.assertIn("[REDACTED]", context)
        self.assertNotIn("credentials.json", context)
        self.assertIn("START_OF_CORE_FILE", context)
        self.assertIn("END_OF_CORE_FILE", context)
        self.assertIn("Middle of file omitted", context)

    def test_local_commit_includes_new_files_in_the_approved_workspace(self):
        target, _branch = workspace.ensure_worktree(self.mission, self.base)
        new_file = target / "worker" / "src" / "generated-improvement.ts"
        new_file.write_text("export const generated = true;\n")
        expected = {"worker/src/generated-improvement.ts": hashlib.sha256(new_file.read_bytes()).hexdigest()}
        changed, revision = workspace.commit_isolated_changes(
            target, self.mission, "Add generated improvement", expected
        )
        self.assertEqual(["worker/src/generated-improvement.ts"], changed)
        self.assertNotEqual(self.base, revision)
        self.assertEqual("", subprocess.check_output(["git", "status", "--porcelain"], cwd=target, text=True))

    def test_commit_rejects_workspace_bytes_changed_after_guest_validation(self):
        target, _branch = workspace.ensure_worktree(self.mission, self.base)
        relative = "worker/src/validated-source.ts"
        source = target / relative
        source.write_text("export const approved = true;\\n", encoding="utf-8")
        expected = {relative: hashlib.sha256(source.read_bytes()).hexdigest()}
        source.write_text("export const approved = false;\\n", encoding="utf-8")

        with self.assertRaisesRegex(workspace.WorkspaceError, "differs from the guest-validated file hash"):
            workspace.commit_isolated_changes(
                target, self.mission, "Must not commit mutated validation output", expected
            )

        self.assertEqual(
            self.base,
            subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=target, text=True).strip(),
        )
        self.assertIn("approved = false", source.read_text(encoding="utf-8"))

    def test_commit_uses_immutable_validated_tree_if_worktree_changes_after_snapshot(self):
        target, _branch = workspace.ensure_worktree(self.mission, self.base)
        relative = "worker/src/validated-source.ts"
        source = target / relative
        approved_content = "export const approved = true;\\n"
        source.write_text(approved_content, encoding="utf-8")
        expected = {relative: hashlib.sha256(source.read_bytes()).hexdigest()}

        original_run = subprocess.run
        mutated = {"value": False}

        def mutate_after_tree(args, *positional, **kwargs):
            result = original_run(args, *positional, **kwargs)
            if (not mutated["value"] and isinstance(args, (list, tuple))
                    and list(args)[:2] == ["git", "write-tree"] and result.returncode == 0):
                source.write_text("export const approved = false;\\n", encoding="utf-8")
                mutated["value"] = True
            return result

        with patch.object(workspace.subprocess, "run", side_effect=mutate_after_tree):
            with self.assertRaisesRegex(workspace.WorkspaceError, "Workspace changed after the validated commit snapshot"):
                workspace.commit_isolated_changes(
                    target, self.mission, "Commit only the validated tree", expected
                )

        committed = subprocess.check_output(
            ["git", "show", "HEAD:" + relative], cwd=target, text=True
        )
        self.assertEqual(approved_content, committed)
        self.assertIn("approved = false", source.read_text(encoding="utf-8"))
        self.assertTrue(subprocess.check_output(
            ["git", "status", "--porcelain"], cwd=target, text=True
        ))

    def test_local_commit_uses_restricted_environment_and_disables_git_hooks(self):
        target, _branch = workspace.ensure_worktree(self.mission, self.base)
        new_file = target / "worker" / "src" / "generated-improvement.ts"
        new_file.write_text("export const generated = true;\n")

        hooks_dir = Path(self.temp.name) / "configured-hooks"
        hooks_dir.mkdir()
        marker = Path(self.temp.name) / "hook-executed"
        for hook_name in ("pre-commit", "post-commit"):
            hook = hooks_dir / hook_name
            hook.write_text("#!/bin/sh\nprintf ran > '" + str(marker) + "'\n")
            hook.chmod(0o755)
        subprocess.run(
            ["git", "config", "core.hooksPath", str(hooks_dir)],
            cwd=self.root, check=True,
        )

        isolated_home = Path(self.temp.name) / "isolated-home"
        isolated_home.mkdir()
        original_run = subprocess.run
        captured = {}

        def capture_commit(args, *positional, **kwargs):
            if isinstance(args, (list, tuple)) and "commit-tree" in args:
                captured["args"] = list(args)
                captured["env"] = dict(kwargs.get("env") or {})
            return original_run(args, *positional, **kwargs)

        with patch.dict(os.environ, {
            "PATH": os.environ.get("PATH", "/usr/bin"),
            "HOME": str(isolated_home),
            "GITHUB_TOKEN": "must-not-leak",
            "OPENAI_API_KEY": "must-not-leak",
            "AWS_SECRET_ACCESS_KEY": "must-not-leak",
        }, clear=True):
            with patch.object(workspace.subprocess, "run", side_effect=capture_commit):
                expected = {"worker/src/generated-improvement.ts": hashlib.sha256(new_file.read_bytes()).hexdigest()}
                changed, revision = workspace.commit_isolated_changes(
                    target, self.mission, "Add generated improvement", expected
                )

        self.assertEqual(["worker/src/generated-improvement.ts"], changed)
        self.assertTrue(revision)
        self.assertIn("core.hooksPath=" + os.devnull, captured["args"])
        self.assertIn("commit.gpgsign=false", captured["args"])
        self.assertEqual("1", captured["env"]["GIT_CONFIG_NOSYSTEM"])
        self.assertEqual(os.devnull, captured["env"]["GIT_CONFIG_GLOBAL"])
        for secret_name in ("GITHUB_TOKEN", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY", "SSH_AUTH_SOCK"):
            self.assertNotIn(secret_name, captured["env"])
        self.assertFalse(marker.exists(), "Repository-configured hooks must not execute during autonomous commits.")

    def test_ai_gateway_retries_transient_mobile_dns_failure_with_fresh_signed_nonce(self):
        import json
        import socket
        import urllib.error
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        private_key = ec.generate_private_key(ec.SECP256R1())
        private_pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        ).decode("ascii")

        read_limits = []
        class FakeResponse:
            def __enter__(self):
                return self
            def __exit__(self, *_args):
                return None
            def read(self, limit):
                read_limits.append(limit)
                return json.dumps({"reply": "patch proposal"}).encode()

        captured = []
        def capture_request(req, timeout):
            captured.append(req)
            if len(captured) == 1:
                raise urllib.error.URLError(socket.gaierror("temporary DNS failure"))
            return FakeResponse()

        with patch.dict(os.environ, {
            "JARVIS_AI_GATEWAY_URL": "https://staging.example.invalid",
            "JARVIS_CI_DEVICE_ID": "ci-device-test",
            "JARVIS_CI_PRIVATE_KEY_PEM": private_pem,
        }, clear=False):
            with patch.object(workspace.urllib.request, "urlopen", side_effect=capture_request) as mocked:
                with patch.object(workspace.time, "sleep"):
                    reply = workspace.ask_model("make a safe improvement", "approved source context")

        self.assertEqual("patch proposal", reply)
        self.assertEqual([24_001], read_limits)
        self.assertEqual(2, mocked.call_count)
        self.assertEqual(2, len(captured))
        nonces = [req.get_header("X-jarvis-nonce") for req in captured]
        self.assertTrue(all(nonces))
        self.assertNotEqual(nonces[0], nonces[1], "Each retry must use a fresh replay-protected nonce.")
        for req in captured:
            self.assertEqual("ci-device-test", req.get_header("X-jarvis-device-id"))
            self.assertEqual("POST", req.get_method())
            timestamp = req.get_header("X-jarvis-timestamp")
            nonce = req.get_header("X-jarvis-nonce")
            signature_text = req.get_header("X-jarvis-signature")
            self.assertTrue(signature_text)
            body = req.data
            request_payload = __import__("json").loads(body)
            self.assertEqual("jarvis_patch_v1", request_payload.get("outputFormat"))
            body_hash = __import__("hashlib").sha256(body).hexdigest()
            canonical = ".".join((timestamp, nonce, "POST", "/v1/chat", body_hash)).encode("utf-8")
            signature = __import__("base64").urlsafe_b64decode(
                signature_text + "=" * (-len(signature_text) % 4)
            )
            private_key.public_key().verify(signature, canonical, ec.ECDSA(hashes.SHA256()))

    def test_ai_empty_patch_is_reported_as_no_change(self):
        import json
        summary, patch_text = workspace.parse_ai_patch(json.dumps({
            "summary": "No safe improvement identified",
            "patch": "",
        }))
        self.assertEqual("No safe improvement identified", summary)
        self.assertEqual("", patch_text)

    def test_preimplementation_review_blocks_test_assertion_removal_before_apply(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        workspace.ensure_worktree(mission, self.base)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 2;\n"
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n+++ b/tests/test_existing.py\n"
            "@@ -1,2 +1,1 @@\n def test_existing():\n-    assert True\n"
        )
        with self.assertRaisesRegex(workspace.WorkspaceError, "test_assertion_regression"):
            workspace.review_patch_before_apply(patch_text, mission)
        target = workspace.workspace_for(mission)
        self.assertEqual("export const answer = 1;\n",
                         (target / "worker/src/sample.ts").read_text())
        self.assertEqual("def test_existing():\n    assert True\n",
                         (target / "tests/test_existing.py").read_text())

    def test_preimplementation_review_accepts_scoped_source_and_test_patch_without_applying(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        workspace.ensure_worktree(mission, self.base)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 2;\n"
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\n"
            "--- a/tests/test_existing.py\n+++ b/tests/test_existing.py\n"
            "@@ -1,2 +1,2 @@\n def test_existing():\n-    assert True\n+    assert 1 == 1\n"
        )
        result = workspace.review_patch_before_apply(patch_text, mission)
        self.assertTrue(result["ok"], result)
        self.assertEqual(["tests/test_existing.py", "worker/src/sample.ts"],
                         result["changed_files"])
        target = workspace.workspace_for(mission)
        self.assertEqual("export const answer = 1;\n",
                         (target / "worker/src/sample.ts").read_text())

    def test_preimplementation_review_normalizes_escaped_headerless_model_patch(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        workspace.ensure_worktree(mission, self.base)
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\\n"
            "--- a/worker/src/sample.ts\\n"
            "+++ b/worker/src/sample.ts\\n"
            "-export const answer = 1;\\n"
            "+export const answer = 2;\\n"
            "diff --git a/tests/test_existing.py b/tests/test_existing.py\\n"
            "--- a/tests/test_existing.py\\n"
            "+++ b/tests/test_existing.py\\n"
            "+from pathlib import Path\\n"
            " def test_existing():\\n"
            "-    assert True\\n"
            "+    assert \"answer = 2\" in Path(\"worker/src/sample.ts\").read_text()\\n"
        )
        # The model sometimes serializes patch line breaks twice. Review must
        # normalize exactly the same patch that apply_patch will later consume.
        result = workspace.review_patch_before_apply(patch_text, mission)
        self.assertTrue(result["ok"], result)
        self.assertCountEqual(["tests/test_existing.py", "worker/src/sample.ts"], result["changed_files"])
        target = workspace.workspace_for(mission)
        self.assertEqual("export const answer = 1;\n",
                         (target / "worker/src/sample.ts").read_text())
        self.assertEqual("def test_existing():\n    assert True\n",
                         (target / "tests/test_existing.py").read_text())
    def test_autonomous_loop_generates_applies_and_validates_patch(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 99;\n"
            "diff --git a/tests/test_sample.py b/tests/test_sample.py\n"
            "--- /dev/null\n+++ b/tests/test_sample.py\n"
            "@@ -0,0 +1,5 @@\n"
            "+import unittest\n+from pathlib import Path\n"
            "+class SampleTests(unittest.TestCase):\n"
            "+    def test_answer_is_99(self):\n"
            "+        self.assertIn(\"answer = 99\", Path(\"worker/src/sample.ts\").read_text())\n"
        )
        with patch.object(workspace, "ask_model", return_value='{"summary":"Improve sample","patch":' + __import__("json").dumps(patch_text) + '}'), \
             patch.object(
                 workspace, "validate",
                 side_effect=lambda _request, active_mission: successful_validation(
                     active_mission, attempt_id="attempt-validation-002",
                     receipt_sha256="c" * 64, workspace_digest="d" * 64,
                     results=[{"check": "python_tests", "exit_code": 0},
                              {"check": "worker_tests", "exit_code": 0}],
                 ),
             ) as validate_mock:
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)
        self.assertEqual(
            ["python_tests", "worker_tests"],
            validate_mock.call_args.args[0]["checks"],
        )
        self.assertTrue(result["ok"], result)
        self.assertEqual(["tests/test_sample.py", "worker/src/sample.ts"], result["changed_files"])
        self.assertIn("99", (Path(result["workspace"]) / "worker/src/sample.ts").read_text())
        self.assertIn("not pushed", result["evidence"])
        self.assertNotEqual(self.base, result["revision"])
        self.assertEqual("", subprocess.check_output(["git", "status", "--porcelain"], cwd=result["workspace"], text=True))
        self.assertIn("JARVIS self-improvement", subprocess.check_output(
            ["git", "log", "-1", "--format=%s"], cwd=result["workspace"], text=True
        ))
        ledger = workspace._LEDGER.load_mission("test-mission", workspace.MISSION_LEDGER_ROOT)
        self.assertEqual("completed", ledger["tasks"][0]["status"])
        self.assertEqual("committed_and_validated", ledger["tasks"][0]["checkpoint"]["phase"])
        self.assertTrue(ledger["tasks"][0]["evidence"][-1]["passed"])


    def test_draft_pr_requires_separate_explicit_approval(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        with self.assertRaises(workspace.WorkspaceError):
            workspace.publish_draft_pr({"base_revision": self.base}, self.mission)

    def test_draft_pr_rejects_expired_separate_approval(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        now = int(time.time() * 1000)
        approved = dict(self.mission, publish_draft_pr_approved_by_user=True,
                        publish_draft_pr_approved_at_ms=now - 120000,
                        publish_draft_pr_expires_at_ms=now - 60000)
        with self.assertRaises(workspace.WorkspaceError):
            workspace.publish_draft_pr({"base_revision": self.base}, approved)

    def test_draft_pr_rejects_missing_validation_evidence_before_network(self):
        workspace.inspect({"base_revision": self.base}, self.mission)
        now = int(time.time() * 1000)
        approved = dict(self.mission, publish_draft_pr_approved_by_user=True,
                        publish_draft_pr_approved_at_ms=now - 1000,
                        publish_draft_pr_expires_at_ms=now + 60000)
        def allow_git_only(args, cwd, timeout=120):
            if args[0] != "git":
                raise AssertionError("Network command must not run without validation evidence.")
            return subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, timeout=timeout, check=False)
        with patch.object(workspace, "run", side_effect=allow_git_only):
            with self.assertRaises(workspace.WorkspaceError):
                workspace.publish_draft_pr({"base_revision": self.base}, approved)

    def test_autonomous_success_persists_revision_bound_validation_evidence(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 77;\n"
            "diff --git a/tests/test_evidence.py b/tests/test_evidence.py\n"
            "--- /dev/null\n+++ b/tests/test_evidence.py\n"
            "@@ -0,0 +1,5 @@\n"
            "+import unittest\n+from pathlib import Path\n"
            "+class EvidenceTests(unittest.TestCase):\n"
            "+    def test_answer_is_77(self):\n"
            "+        self.assertIn(\"answer = 77\", Path(\"worker/src/sample.ts\").read_text())\n"
        )
        model_reply = '{"summary":"Evidence fixture","patch":' + __import__("json").dumps(patch_text) + '}'
        with patch.object(workspace, "ask_model", return_value=model_reply), \
             patch.object(
                 workspace, "validate",
                 side_effect=lambda _request, active_mission: successful_validation(
                     active_mission, attempt_id="attempt-validation-001",
                     receipt_sha256="a" * 64, workspace_digest="b" * 64,
                     results=[{"check": "python_tests", "exit_code": 0},
                              {"check": "worker_tests", "exit_code": 0}],
                 ),
             ):
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)
        self.assertTrue(result["ok"], result)
        report = __import__("json").loads(workspace.validation_report_path(mission).read_text())
        self.assertEqual(result["revision"], report["revision"])
        self.assertEqual(self.base, report["base_revision"])
        self.assertEqual(["python_tests", "worker_tests"], report["checks"])
        self.assertEqual(0o600, workspace.validation_report_path(mission).stat().st_mode & 0o777)
        self.assertEqual("attempt-validation-001", report["supervisor_evidence"]["attempt_id"])
        self.assertTrue(report["validated_file_sha256"])
        self.assertEqual(
            result["validation_file_sha256"],
            {path: report["validated_file_sha256"][path] for path in result["changed_files"]},
        )


    def test_validation_report_rejects_invalid_or_out_of_scope_file_hashes(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        supervisor = {
            "attempt_id": "attempt-validation-unsafe-manifest",
            "workspace_digest": "b" * 64,
            "receipt_sha256": "a" * 64,
        }
        for manifest in (
            {"../outside.py": "c" * 64},
            {"worker/src/sample.ts": "not-a-sha256"},
            {"worker/src/../outside.py": "c" * 64},
        ):
            with self.subTest(manifest=manifest):
                with self.assertRaises(workspace.WorkspaceError):
                    workspace.record_validation_evidence(
                        self.root, mission, "Unsafe manifest",
                        ["python_tests"], [{"check": "python_tests", "exit_code": 0}],
                        self.base, self.base, supervisor_evidence=supervisor,
                        workspace_file_sha256=manifest,
                    )

    def test_validation_report_refuses_to_persist_without_supervisor_receipt(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        with self.assertRaises(workspace.WorkspaceError):
            workspace.record_validation_evidence(
                self.root, mission, "Missing receipt",
                ["python_tests"], [{"check": "python_tests", "exit_code": 0}],
                self.base, self.base,
            )

    def test_worker_validation_targets_the_actual_worker_package(self):
        self.assertEqual(
            [["npm", "--prefix", "worker", "test"],
             ["npm", "--prefix", "worker", "run", "typecheck"]],
            workspace.CHECKS["worker_tests"]
        )


    def test_autonomous_loop_repairs_failed_validation_and_revalidates(self):
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        first_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 1;\n+export const answer = 2;\n"
            "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
            "--- /dev/null\n+++ b/tests/test_answer.py\n"
            "@@ -0,0 +1,5 @@\n"
            "+import unittest\n+from pathlib import Path\n"
            "+class AnswerTests(unittest.TestCase):\n"
            "+    def test_answer_matches_source(self):\n"
            "+        self.assertIn(\"answer = 2\", Path(\"worker/src/sample.ts\").read_text())\n"
        )
        repair_patch = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n-export const answer = 2;\n+export const answer = 3;\n"
            "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
            "--- a/tests/test_answer.py\n+++ b/tests/test_answer.py\n"
            "@@ -5 +5 @@\n"
            "-        self.assertIn(\"answer = 2\", Path(\"worker/src/sample.ts\").read_text())\n"
            "+        self.assertIn(\"answer = 3\", Path(\"worker/src/sample.ts\").read_text())\n"
        )
        import json
        replies = [
            json.dumps({"summary": "First attempt", "patch": first_patch}),
            json.dumps({"summary": "Repair failed validation", "patch": repair_patch}),
        ]
        validation_sequence = [
            {"ok": False, "results": [{"check": "worker_tests", "exit_code": 1, "output": "assertion failed"}]},
            lambda _request, active_mission: successful_validation(
                active_mission, attempt_id="attempt-validation-003",
                receipt_sha256="e" * 64, workspace_digest="f" * 64,
                results=[{"check": "python_tests", "exit_code": 0},
                         {"check": "worker_tests", "exit_code": 0}],
            ),
        ]

        def validate_next(request, active_mission):
            outcome = validation_sequence.pop(0)
            return outcome(request, active_mission) if callable(outcome) else outcome
        with patch.object(workspace, "ask_model", side_effect=replies) as model, \
             patch.object(workspace, "validate", side_effect=validate_next) as validator:
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)
        self.assertTrue(result["ok"], result)
        self.assertEqual(2, model.call_count)
        self.assertEqual(2, validator.call_count)
        self.assertEqual(2, len(result["attempts"]))
        self.assertFalse(result["attempts"][0]["validation_ok"])
        self.assertTrue(result["attempts"][1]["validation_ok"])
        self.assertIn("3", (Path(result["workspace"]) / "worker/src/sample.ts").read_text())
        self.assertIn("answer = 3", (Path(result["workspace"]) / "tests/test_answer.py").read_text())


    def test_autonomous_loop_stops_after_two_repairs_without_false_success(self):
        import json
        mission = dict(self.mission, allowed_paths=["worker/src", "tests"])
        patches = []
        for index, (before, after) in enumerate(((1, 2), (2, 3), (3, 4))):
            source_patch = (
                "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
                "--- a/worker/src/sample.ts\n+++ b/worker/src/sample.ts\n"
                "@@ -1 +1 @@\n"
                f"-export const answer = {before};\n"
                f"+export const answer = {after};\n"
            )
            if index == 0:
                test_patch = (
                    "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
                    "--- /dev/null\n+++ b/tests/test_answer.py\n"
                    "@@ -0,0 +1,5 @@\n"
                    "+import unittest\n+from pathlib import Path\n"
                    "+class AnswerTests(unittest.TestCase):\n"
                    "+    def test_answer_matches_source(self):\n"
                    f"+        self.assertIn(\"answer = {after}\", Path(\"worker/src/sample.ts\").read_text())\n"
                )
            else:
                test_patch = (
                    "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
                    "--- a/tests/test_answer.py\n+++ b/tests/test_answer.py\n"
                    "@@ -5 +5 @@\n"
                    f"-        self.assertIn(\"answer = {before}\", Path(\"worker/src/sample.ts\").read_text())\n"
                    f"+        self.assertIn(\"answer = {after}\", Path(\"worker/src/sample.ts\").read_text())\n"
                )
            patches.append(source_patch + test_patch)
        replies = [
            json.dumps({"summary": f"Attempt {index}", "patch": patch_text})
            for index, patch_text in enumerate(patches, start=1)
        ]
        failed_validation = {
            "ok": False,
            "results": [{"check": "worker_tests", "exit_code": 1, "output": "controlled failure"}],
        }
        with patch.object(workspace, "ask_model", side_effect=replies) as model, \
             patch.object(workspace, "validate", return_value=failed_validation) as validator:
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)

        self.assertFalse(result["ok"])
        self.assertEqual(3, model.call_count)  # initial attempt plus at most two repairs
        self.assertEqual(3, validator.call_count)
        self.assertEqual(3, len(result["attempts"]))
        self.assertTrue(all(not attempt["validation_ok"] for attempt in result["attempts"]))
        self.assertIn("No fully green result", result["error"])
        self.assertIn("4", (Path(result["workspace"]) / "worker/src/sample.ts").read_text())
        self.assertIn("answer = 4", (Path(result["workspace"]) / "tests/test_answer.py").read_text())
        self.assertEqual(self.base, subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.root, text=True
        ).strip())  # the primary checkout remains untouched
        ledger = workspace._LEDGER.load_mission("test-mission", workspace.MISSION_LEDGER_ROOT)
        self.assertEqual("failed", ledger["tasks"][0]["status"])
        self.assertFalse(ledger["tasks"][0]["evidence"][-1]["passed"])


    def test_termux_bridge_routes_bounded_mission_and_resolves_device_base(self):
        import importlib.util
        from types import SimpleNamespace

        agent_path = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_termux_agent.py"
        adapter = self.root / "scripts" / "jarvis_self_improvement_workspace.py"
        adapter.parent.mkdir(parents=True, exist_ok=True)
        adapter.write_text("# isolated adapter fixture\n", encoding="utf-8")
        agent_spec = importlib.util.spec_from_file_location("jarvis_termux_agent_bridge_test", agent_path)
        agent = importlib.util.module_from_spec(agent_spec)
        agent_spec.loader.exec_module(agent)

        adapter_result = subprocess.CompletedProcess(
            ["python", "jarvis_self_improvement_workspace.py"], 0,
            stdout='{"ok":true,"operation":"run_mission","status":"paused"}\n',
        )
        with patch.object(agent, "PROJECT", self.root), \
             patch.object(agent, "git", return_value=subprocess.CompletedProcess(
                 ["git", "rev-parse", "HEAD"], 0, stdout=self.base + "\n"
             )), \
             patch.object(agent.subprocess, "run", return_value=adapter_result) as invoke:
            result = agent.run_task("self_improvement_workspace", {
                "operation": "run_mission",
                "max_tasks": 2,
                "mission": self.mission,
            })

        self.assertTrue(result["ok"])
        self.assertEqual("paused", result["status"])
        command = invoke.call_args.args[0]
        self.assertEqual("run_mission", command[2])
        request = json.loads(command[4])
        self.assertEqual(self.base, request["base_revision"])
        self.assertEqual(2, request["max_tasks"])


    def test_termux_agent_persists_and_resumes_standing_mission_until_paused(self):
        agent_path = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_termux_agent.py"
        spec = importlib.util.spec_from_file_location("jarvis_termux_agent_standing_test", agent_path)
        agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        active_file = self.workspaces / "active_mission.json"
        with (
            patch.object(agent, "ACTIVE_MISSION_FILE", active_file),
            patch.object(agent, "PROJECT", self.root),
        ):
            agent.save_active_mission({"mission": self.mission})
            saved = agent.load_active_mission()
            self.assertEqual("active", saved["state"])
            self.assertTrue(saved["mission"]["standing_authorization"])
            with patch.object(agent, "run_task", return_value={
                "ok": True, "status": "paused", "completed_in_batch": 2,
                "next_task": {"id": "brain"},
            }) as run_task, patch.object(agent, "report") as report:
                agent.continue_active_mission({"device_id": "termux-test"})
            self.assertTrue(active_file.exists())
            self.assertEqual("start_or_resume_mission", run_task.call_args.args[1]["operation"])
            report.assert_called_once()
            with self.assertRaisesRegex(RuntimeError, "does not match"):
                agent.clear_active_mission("different-mission")
            self.assertTrue(active_file.exists())
            wrong_pause = agent.run_task("self_improvement_workspace", {
                "operation": "pause_mission", "mission": {"id": "different-mission"},
            })
            self.assertFalse(wrong_pause["ok"])
            self.assertTrue(active_file.exists())
            pause = agent.run_task("self_improvement_workspace", {
                "operation": "pause_mission", "mission": {"id": self.mission["id"]},
            })
            self.assertTrue(pause["ok"], pause)
            self.assertIsNone(agent.load_active_mission())

    def test_stale_mission_completion_cannot_clear_a_newer_active_mission(self):
        agent_path = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_termux_agent.py"
        spec = importlib.util.spec_from_file_location("jarvis_termux_agent_stale_completion_test", agent_path)
        agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        active_file = self.workspaces / "active_mission.json"
        newer_mission = dict(self.mission, id="mission-newer")
        with (
            patch.object(agent, "ACTIVE_MISSION_FILE", active_file),
            patch.object(agent, "PROJECT", self.root),
        ):
            agent.save_active_mission({"mission": self.mission})

            def complete_old_mission(*_args, **_kwargs):
                agent.save_active_mission({"mission": newer_mission})
                return {"ok": True, "status": "completed"}

            with patch.object(agent, "run_task", side_effect=complete_old_mission):
                with self.assertRaisesRegex(RuntimeError, "does not match"):
                    agent.continue_active_mission({"device_id": "termux-test"})

            current = agent.load_active_mission()
            self.assertEqual("mission-newer", current["mission"]["id"])

    def test_termux_agent_does_not_resume_a_blocked_standing_mission(self):
        agent_path = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_termux_agent.py"
        spec = importlib.util.spec_from_file_location("jarvis_termux_agent_blocked_test", agent_path)
        agent = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(agent)
        active_file = self.workspaces / "active_mission.json"
        with patch.object(agent, "ACTIVE_MISSION_FILE", active_file):
            agent.save_private(active_file, {
                "schema_version": 1, "state": "blocked",
                "mission": dict(self.mission, standing_authorization=True),
                "max_tasks": 2,
            })
            with patch.object(agent, "run_task") as run_task:
                agent.continue_active_mission({"device_id": "termux-test"})
            run_task.assert_not_called()

    def test_continuous_cycle_uses_evaluator_decision_and_persists_outcome(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence={"passed": True, "checks": [{"passed": True}]},
            )
        workspace.ensure_worktree(self.mission, self.base)
        decision = {
            "evaluation_id": "evaluator-test-001",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Improve the Brain specialist because persisted routing evidence is incomplete.",
            "rationale": "Brain was selected from mission evidence.",
            "selected": {"target_id": "brain", "target": "Brain", "score": 85},
        }
        with patch.object(workspace._EVALUATOR, "evaluate_and_decide", return_value=decision) as evaluate, \
             patch.object(workspace, "_execute_evaluated_specialist_cycle", return_value={
                 "ok": True, "status": "no_change", "revision": self.base, "changed_files": [],
             }) as dispatch:
            result = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
        evaluate.assert_called_once()
        self.assertEqual(decision, dispatch.call_args.args[3])
        self.assertEqual(self.base, dispatch.call_args.args[5])
        self.assertEqual("brain", result["evaluation"]["selected_target"])
        self.assertEqual("identified", result["engine_handoffs"]["capability_growth"]["status"])
        self.assertEqual("no_change", result["engine_handoffs"]["self_improvement"]["status"])
        self.assertFalse(result["engine_handoffs"]["self_improvement"]["validated_execution"])
        state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual("evaluator-test-001", state["last_evaluation"]["evaluation_id"])
        self.assertEqual("no_change", state["cycle_history"][-1]["outcome"])
        self.assertEqual("brain", state["cycle_history"][-1]["target_id"])
        self.assertEqual(result["engine_handoffs"], state["last_engine_handoffs"])
        self.assertIn("capability_trust_provider_status", result)


    def test_real_evaluator_capability_growth_and_self_improvement_executor_handoff(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        # Keep the roadmap complete while retaining one explicit failed
        # acceptance signal for the evaluator to rank as the next repair.
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            evidence = {
                "passed": task["id"] != "brain",
                "checks": [{"passed": task["id"] != "brain"}],
            }
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence=evidence,
            )
        workspace.ensure_worktree(self.mission, self.base)
        observed = []

        def isolated_executor(*args):
            # The capability gap must already be durably recorded before the
            # isolated implementation executor receives the evaluated task.
            engine = workspace._GROWTH.CapabilityGrowthEngine(
                workspace.MISSION_LEDGER_ROOT / "capability-growth",
                attestation_verifier=lambda _attestation: False,
            )
            gaps = engine.list_gaps()
            observed.extend(gaps)
            decision = args[3]
            self.assertEqual("brain", decision["selected"]["target_id"])
            return {
                "ok": True,
                "status": "completed",
                "revision": "c" * 40,
                "changed_files": ["worker/src/sample.ts"],
                "validation_attempt_id": "attempt-three-engine-001",
                "validation_receipt_sha256": "f" * 64,
                "validation_workspace_digest": "e" * 64,
                "validation_file_sha256": {"worker/src/sample.ts": "1" * 64},
                "evidence": "The bounded executor returned a receipt-bound validation result.",
            }

        with patch.object(workspace, "_execute_evaluated_specialist_cycle",
                          side_effect=isolated_executor) as dispatch:
            result = workspace.start_or_resume_mission(
                {"base_revision": self.base}, self.mission
            )

        self.assertEqual(1, len(observed))
        self.assertEqual("identified", observed[0]["status"])
        self.assertEqual("brain", observed[0]["target_id"])
        self.assertEqual(1, dispatch.call_count)
        self.assertEqual("brain", result["evaluation"]["selected_target"])
        handoffs = result["engine_handoffs"]
        self.assertEqual("identified", handoffs["capability_growth"]["status"])
        self.assertTrue(handoffs["self_improvement"]["validated_execution"])
        self.assertEqual("attempt-three-engine-001",
                         handoffs["self_improvement"]["validation_attempt_id"])
        self.assertFalse(handoffs["capability_growth"]["permissions_granted"])
        self.assertEqual("awaiting_implementation_artifact",
                         handoffs["capability_growth"]["candidate_state"])
        state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual(result["engine_handoffs"], state["last_engine_handoffs"])
        self.assertEqual("improved", state["cycle_history"][-1]["outcome"])


    def test_failed_cycle_records_attempt_and_reuses_immutable_decision_on_retry(self):
        plan = workspace._ROADMAP.build_mission_plan()
        record = workspace._LEDGER.create_mission(
            self.mission["id"], plan["goal"], plan["tasks"],
            approved_by_user=True, root=workspace.MISSION_LEDGER_ROOT,
        )
        for task in list(record["tasks"]):
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "running",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
            )
            record = workspace._LEDGER.transition_task(
                self.mission["id"], task["id"], "completed",
                expected_revision=record["revision"], root=workspace.MISSION_LEDGER_ROOT,
                evidence={"passed": True, "checks": [{"passed": True}]},
            )
        workspace.ensure_worktree(self.mission, self.base)
        decision = {
            "evaluation_id": "stable-cycle-decision-001",
            "decision_type": "targeted_repair_or_quality_improvement",
            "objective": "Repair the measured Brain routing regression.",
            "rationale": "A persisted acceptance check failed.",
            "selected": {"target_id": "brain", "target": "Brain", "score": 98},
        }
        with patch.object(workspace._EVALUATOR, "evaluate_and_decide", return_value=decision) as evaluate, \
             patch.object(workspace, "_execute_evaluated_specialist_cycle", side_effect=[
                 {"ok": False, "status": "failed", "error": "worker validation failed",
                  "revision": self.base, "evidence": "failed test output"},
                 {"ok": True, "status": "no_change", "revision": self.base, "changed_files": []},
             ]) as dispatch:
            first = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)
            state_after_failure = workspace._load_continuous_state(self.mission["id"])
            self.assertEqual("failed", state_after_failure["cycle_history"][-1]["outcome"])
            self.assertEqual(1, state_after_failure["cycle_history"][-1]["attempt"])
            self.assertEqual("brain", state_after_failure["cycle_history"][-1]["target_id"])
            cycle_id = state_after_failure["current_cycle_id"]
            second = workspace.start_or_resume_mission({"base_revision": self.base}, self.mission)

        self.assertFalse(first["ok"])
        self.assertIn("engine_handoffs", first)
        self.assertEqual("failed", first["engine_handoffs"]["self_improvement"]["status"])
        self.assertTrue(second["ok"])
        self.assertEqual(1, evaluate.call_count)
        self.assertEqual(cycle_id, dispatch.call_args_list[0].args[4])
        self.assertEqual(cycle_id, dispatch.call_args_list[1].args[4])
        self.assertEqual(decision, dispatch.call_args_list[0].args[3])
        self.assertEqual(decision, dispatch.call_args_list[1].args[3])
        final_state = workspace._load_continuous_state(self.mission["id"])
        self.assertEqual(["failed", "no_change"],
                         [item["outcome"] for item in final_state["cycle_history"][-2:]])
        self.assertIsNone(final_state["current_cycle_id"])


    def test_mission_execution_lock_rejects_overlapping_executor_and_releases_on_exit(self):
        lock = workspace.mission_execution_lock(self.mission["id"])
        lock.__enter__()
        try:
            with self.assertRaisesRegex(workspace.WorkspaceError, "already has an active executor"):
                with workspace.mission_execution_lock(self.mission["id"]):
                    self.fail("second executor must never enter")
        finally:
            lock.__exit__(None, None, None)

        # Process death releases the kernel-held lock; a subsequent poll can resume.
        with workspace.mission_execution_lock(self.mission["id"]):
            pass

    def test_execution_lock_is_per_mission_and_rejects_symlink_store(self):
        with workspace.mission_execution_lock(self.mission["id"]):
            with workspace.mission_execution_lock("different-mission"):
                pass

        ledger_target = self.workspaces / "real-ledger"
        ledger_target.mkdir(parents=True)
        ledger_link = self.workspaces / "ledger-link"
        ledger_link.symlink_to(ledger_target, target_is_directory=True)
        with patch.object(workspace, "MISSION_LEDGER_ROOT", ledger_link):
            with self.assertRaisesRegex(workspace.WorkspaceError, "directory is unsafe"):
                with workspace.mission_execution_lock("symlink-mission"):
                    self.fail("symlink-backed ledger directory must be rejected")


    def test_command_runner_does_not_inherit_secret_environment(self):
        completed = subprocess.CompletedProcess(["echo", "safe"], 0, "safe")
        with patch.dict("os.environ", {
            "PATH": "/usr/bin", "HOME": "/tmp/jarvis-home",
            "GITHUB_TOKEN": "must-not-leak", "OPENAI_API_KEY": "must-not-leak",
            "AWS_SECRET_ACCESS_KEY": "must-not-leak", "SUPABASE_SERVICE_ROLE_KEY": "must-not-leak",
            "JAVA_HOME": "/opt/java",
        }, clear=True):
            with patch.object(workspace.subprocess, "run", return_value=completed) as mocked:
                result = workspace.run(["echo", "safe"], self.root)
        self.assertEqual(result.returncode, 0)
        child_env = mocked.call_args.kwargs["env"]
        self.assertEqual(child_env["PATH"], "/usr/bin")
        self.assertEqual(child_env["JAVA_HOME"], "/opt/java")
        self.assertEqual(child_env["HOME"], "/tmp/jarvis-home")
        for secret_name in ("GITHUB_TOKEN", "OPENAI_API_KEY", "AWS_SECRET_ACCESS_KEY",
                            "SUPABASE_SERVICE_ROLE_KEY", "SSH_AUTH_SOCK"):
            self.assertNotIn(secret_name, child_env)
        self.assertEqual(child_env["GIT_CONFIG_NOSYSTEM"], "1")
        self.assertEqual(child_env["GIT_CONFIG_GLOBAL"], os.devnull)
        self.assertEqual(child_env["GIT_TERMINAL_PROMPT"], "0")


    def test_cancelled_mission_cannot_be_resumed_without_fresh_approval(self):
        with tempfile.TemporaryDirectory() as directory:
            ledger_root = Path(directory)
            mission = {
                "id": "cancelled-mission",
                "goal": "Verify cancelled missions remain terminal",
            }
            record = workspace._LEDGER.create_mission(
                mission["id"], mission["goal"],
                [{"id": "implement", "title": mission["goal"]}],
                approved_by_user=True, root=ledger_root,
            )
            record = workspace._LEDGER.transition_task(
                mission["id"], "implement", "running",
                expected_revision=record["revision"], root=ledger_root,
            )
            workspace._LEDGER.transition_task(
                mission["id"], "implement", "cancelled",
                expected_revision=record["revision"], root=ledger_root,
            )
            with patch.object(workspace, "MISSION_LEDGER_ROOT", ledger_root):
                with self.assertRaisesRegex(workspace.WorkspaceError, "cancelled.*fresh approval"):
                    workspace.ledger_start(mission, "a" * 40, "isolated-test-branch")


if __name__ == "__main__":
    unittest.main()
