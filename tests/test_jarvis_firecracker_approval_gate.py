import importlib.util
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from sandbox.firecracker_host.approval import approval_scope_digest
from sandbox.firecracker_host.protocol import workspace_manifest_digest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_firecracker_approval_gate", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class FirecrackerApprovalGateTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.workspaces = root / "workspaces"
        self.ledger_root = root / "mission-ledger"
        self.target = self.workspaces / "mission-001"
        self.target.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.target)], check=True)
        subprocess.run(["git", "config", "user.email", "approval-gate@example.invalid"], cwd=self.target, check=True)
        subprocess.run(["git", "config", "user.name", "Approval gate test"], cwd=self.target, check=True)
        (self.target / "fixture.py").write_text("value = 1\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.target, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=self.target, check=True)
        self.revision = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=self.target, text=True
        ).strip()
        self.mission = {"id": "mission-001", "max_build_minutes": 1}
        self.approval = self._approval()
        self._patches = [
            patch.object(workspace, "WORKSPACES", self.workspaces),
            patch.object(workspace, "MISSION_LEDGER_ROOT", self.ledger_root),
        ]
        for item in self._patches:
            item.start()
        workspace._LEDGER.create_mission(
            "mission-001",
            "Securely validate specialist changes",
            [{"id": "specialist-voice", "title": "Validate specialist output"}],
            approved_by_user=True,
            root=self.ledger_root,
            authorization={
                "allowed_paths": ["scripts", "tests"],
                "max_changed_files": 20,
                "max_build_minutes": 5,
            },
        )

    def tearDown(self):
        for item in reversed(self._patches):
            item.stop()
        self.temp.cleanup()

    def _approval(self):
        now = int(time.time() * 1000)
        return {
            "schema_version": 1,
            "owner_id": "owner-1",
            "mission_id": "mission-001",
            "attempt_id": "attempt-001",
            "task_id": "specialist-voice",
            "workspace_digest": "a" * 64,
            "fencing_token": "b" * 64,
            "command_profile": "python-tests",
            "allowed_paths": ["scripts", "tests"],
            "resource_limits": {
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 60_000,
                "output_bytes": 65_536,
            },
            "network_policy": "deny_all",
            "issued_at_ms": now,
            "expires_at_ms": now + 60_000,
            "signing_key_id": "owner-key-1",
            "signature": "owner-signed-grant",
        }

    def test_unpersisted_caller_supplied_approval_is_ignored(self):
        calls = []
        fake = lambda **kwargs: calls.append(kwargs)
        with patch.object(workspace, "_SECURE_VALIDATION_EXECUTOR", fake):
            result = workspace.validate(
                {"checks": ["python_tests"]},
                dict(self.mission, execution_approval=self.approval),
            )
        self.assertTrue(result["blocked"])
        self.assertIn("owner-signed execution approval", result["error"])
        self.assertEqual([], calls)

    def test_persisted_owner_approval_is_passed_only_to_secure_executor(self):
        payload = b"verified mission workspace"
        scope = approval_scope_digest(self.approval)
        manifest = {
            "schema_version": 1,
            "attempt_id": self.approval["attempt_id"],
            "task_id": self.approval["task_id"],
            "approval_scope_digest": scope,
            "fencing_token": self.approval["fencing_token"],
            "files": [{
                "path": "scripts/validated.py", "size": len(payload),
                "sha256": __import__("hashlib").sha256(payload).hexdigest(), "mode": 0o644,
            }],
        }
        manifest["workspace_digest"] = workspace_manifest_digest(manifest)
        self.approval["workspace_digest"] = manifest["workspace_digest"]
        record = workspace._LEDGER.load_mission("mission-001", root=self.ledger_root)
        workspace.attach_execution_approval(
            "mission-001", self.approval, expected_revision=record["revision"]
        )
        captured = {}

        def fake_executor(**kwargs):
            captured.update(kwargs)
            digest = manifest["workspace_digest"]
            return {
                "state": "verified",
                "mission_id": "mission-001",
                "attempt_id": "attempt-001",
                "base_revision": self.revision,
                "revision": self.revision,
                "workspace_digest": digest,
                "workspace_manifest": manifest,
                "checks": ["python_tests"],
                "results": [{
                    "check": "python_tests", "profile": "python-tests",
                    "exit_code": 0, "output": "Ran tests\nOK\n",
                }],
                "receipt": {"workspace_digest": digest, "signature": "verified"},
            }

        with patch.object(workspace, "_SECURE_VALIDATION_EXECUTOR", fake_executor):
            result = workspace.validate({"checks": ["python_tests"]}, self.mission)
        self.assertTrue(result["ok"])
        self.assertEqual(self.approval, captured["mission"]["execution_approval"])
        self.assertNotIn("execution_approval", self.mission)
        self.assertEqual("attempt-001", result["attempt_id"])
        self.assertEqual(
            {"scripts/validated.py": manifest["files"][0]["sha256"]},
            result["workspace_file_sha256"],
        )


    def test_workspace_manifest_cannot_override_persisted_owner_approval_digest(self):
        record = workspace._LEDGER.load_mission("mission-001", root=self.ledger_root)
        approval = self.approval
        approval["workspace_digest"] = "f" * 64
        workspace.attach_execution_approval(
            "mission-001", approval, expected_revision=record["revision"]
        )
        calls = []
        def fake_executor(**_kwargs):
            calls.append(True)
            return {
                "state": "verified", "mission_id": "mission-001",
                "attempt_id": "attempt-001", "base_revision": self.revision,
                "revision": self.revision, "workspace_digest": "a" * 64,
                "workspace_manifest": {}, "checks": ["python_tests"],
                "results": [{
                    "check": "python_tests", "profile": "python-tests",
                    "exit_code": 0, "output": "Ran tests",
                }],
                "receipt": {"workspace_digest": "a" * 64, "signature": "verified"},
            }
        with patch.object(workspace, "_SECURE_VALIDATION_EXECUTOR", fake_executor):
            result = workspace.validate({"checks": ["python_tests"]}, self.mission)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("not bound to the persisted owner execution approval", result["error"])
        self.assertEqual([True], calls)

    def test_tampered_receipt_bound_workspace_manifest_blocks_validation(self):
        record = workspace._LEDGER.load_mission("mission-001", root=self.ledger_root)
        approval = self.approval
        scope = approval_scope_digest(approval)
        payload = b"trusted bytes"
        manifest = {
            "schema_version": 1,
            "attempt_id": approval["attempt_id"],
            "task_id": approval["task_id"],
            "approval_scope_digest": scope,
            "fencing_token": approval["fencing_token"],
            "files": [{
                "path": "scripts/validated.py", "size": len(payload),
                "sha256": __import__("hashlib").sha256(payload).hexdigest(), "mode": 0o644,
            }],
        }
        manifest["workspace_digest"] = workspace_manifest_digest(manifest)
        approval["workspace_digest"] = manifest["workspace_digest"]
        workspace.attach_execution_approval(
            "mission-001", approval, expected_revision=record["revision"]
        )
        tampered = dict(manifest)
        tampered["files"] = [dict(manifest["files"][0], sha256="f" * 64)]
        calls = []
        def fake_executor(**_kwargs):
            calls.append(True)
            return {
                "state": "verified", "mission_id": "mission-001",
                "attempt_id": "attempt-001", "base_revision": self.revision,
                "revision": self.revision, "workspace_digest": manifest["workspace_digest"],
                "workspace_manifest": tampered, "checks": ["python_tests"],
                "results": [{
                    "check": "python_tests", "profile": "python-tests",
                    "exit_code": 0, "output": "Ran tests",
                }],
                "receipt": {"workspace_digest": manifest["workspace_digest"], "signature": "verified"},
            }
        with patch.object(workspace, "_SECURE_VALIDATION_EXECUTOR", fake_executor):
            result = workspace.validate({"checks": ["python_tests"]}, self.mission)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("manifest failed owner-scope or canonical digest verification", result["error"])
        self.assertEqual([True], calls)



if __name__ == "__main__":
    unittest.main()
