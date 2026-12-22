import hashlib
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path

from sandbox.firecracker_host.approval import approval_scope_digest
from sandbox.firecracker_host.protocol import workspace_manifest_digest
from sandbox.firecracker_host.workspace_request_builder import (
    OwnerApprovedWorkspaceRequestBuilder, WorkspaceRequestBuilderError,
)


class _Ledger:
    def __init__(self):
        self.registrations = []

    def register_verified_approval(self, **kwargs):
        self.registrations.append(kwargs)


class OwnerApprovedWorkspaceRequestBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "workspace"
        (self.root / "scripts").mkdir(parents=True)
        (self.root / "tests").mkdir()
        self.files = {
            "scripts/voice.py": b"def transcribe(value):\n    return value\n",
            "tests/test_voice.py": b"def test_voice():\n    assert True\n",
        }
        for relative, payload in self.files.items():
            path = self.root / relative
            path.write_bytes(payload)
            path.chmod(0o644)
        self.ledger = _Ledger()
        self.approval = self._make_approval()
        self.builder = OwnerApprovedWorkspaceRequestBuilder(
            ledger=self.ledger,
            expected_owner_id="owner-1",
            expected_signing_key_id="owner-key-1",
            signature_verifier=lambda message, signature, key_id: (
                isinstance(message, bytes)
                and signature == "owner-signed-grant"
                and key_id == "owner-key-1"
            ),
            now_ms=lambda: 1500,
        )

    def tearDown(self):
        self.temp.cleanup()

    def _make_approval(self, command_profile="python-tests"):
        approval = {
            "schema_version": 1,
            "owner_id": "owner-1",
            "mission_id": "mission-001",
            "attempt_id": "attempt-001",
            "task_id": "specialist-voice",
            "workspace_digest": "0" * 64,
            "fencing_token": "b" * 64,
            "command_profile": command_profile,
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
            "issued_at_ms": 1000,
            "expires_at_ms": 2000,
            "signing_key_id": "owner-key-1",
            "signature": "owner-signed-grant",
        }
        files = []
        for relative, payload in sorted(self.files.items()):
            files.append({
                "path": relative,
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "mode": 0o644,
            })
        manifest = {
            "schema_version": 1,
            "attempt_id": approval["attempt_id"],
            "task_id": approval["task_id"],
            "approval_scope_digest": approval_scope_digest(approval),
            "fencing_token": approval["fencing_token"],
            "files": files,
        }
        approval["workspace_digest"] = workspace_manifest_digest(manifest)
        return approval

    def _build(self, approval=None):
        return self.builder(
            target=str(self.root),
            mission={
                "id": "mission-001",
                "tasks": [{"id": "specialist-voice"}],
                "execution_approval": approval or self.approval,
            },
            checks=[{"python-tests": "python_tests", "python-compile": "python_compile", "worker-specialists": "worker_specialist_tests"}[(approval or self.approval)["command_profile"]]],
            profiles=[(approval or self.approval)["command_profile"]],
            base_revision="c" * 40,
        )

    def test_builds_exact_owner_approved_manifest_and_registers_grant(self):
        request = self._build()
        self.assertEqual("attempt-001", request.attempt_id)
        self.assertEqual("specialist-voice", request.task_id)
        self.assertEqual(["scripts", "tests"], request.allowed_paths)
        self.assertEqual(self.approval["resource_limits"], request.limits)
        self.assertEqual(self.approval["workspace_digest"], request.workspace_digest)
        self.assertEqual(set(self.files), set(request.payloads))
        self.assertEqual(1, len(self.ledger.registrations))
        self.assertEqual("attempt-001", self.ledger.registrations[0]["attempt_id"])

    def test_owner_approved_python_compile_profile_is_accepted(self):
        approval = self._make_approval(command_profile="python-compile")
        request = self._build(approval)
        self.assertEqual("python-compile", request.command_profile)
        self.assertEqual(1, len(self.ledger.registrations))

    def test_owner_approved_worker_specialist_profile_is_accepted(self):
        approval = self._make_approval(command_profile="worker-specialists")
        request = self._build(approval)
        self.assertEqual("worker-specialists", request.command_profile)
        self.assertEqual(1, len(self.ledger.registrations))

    def test_changed_workspace_cannot_reuse_owner_approval(self):
        (self.root / "scripts" / "voice.py").write_bytes(b"changed after approval\n")
        with self.assertRaises(WorkspaceRequestBuilderError):
            self._build()
        self.assertEqual([], self.ledger.registrations)

    def test_invalid_owner_signature_does_not_register_grant(self):
        builder = OwnerApprovedWorkspaceRequestBuilder(
            ledger=self.ledger,
            expected_owner_id="owner-1",
            expected_signing_key_id="owner-key-1",
            signature_verifier=lambda *_args: False,
            now_ms=lambda: 1500,
        )
        from unittest.mock import patch
        with patch.object(builder, "_snapshot", side_effect=AssertionError("snapshot must not run")):
            with self.assertRaises(WorkspaceRequestBuilderError):
                builder(
                    target=str(self.root),
                    mission={
                        "id": "mission-001",
                        "tasks": [{"id": "specialist-voice"}],
                        "execution_approval": self.approval,
                    },
                    checks=["python_tests"], profiles=["python-tests"],
                    base_revision="c" * 40,
                )
        self.assertEqual([], self.ledger.registrations)

    def test_symlink_inside_approved_scope_is_rejected(self):
        target = self.root / "scripts" / "linked.py"
        target.symlink_to(self.root / "tests" / "test_voice.py")
        with self.assertRaises(WorkspaceRequestBuilderError):
            self._build()
        self.assertEqual([], self.ledger.registrations)

    def test_symlinked_parent_of_approved_prefix_is_rejected(self):
        external = Path(self.temp.name) / "external"
        external.mkdir()
        (external / "voice.py").write_bytes(self.files["scripts/voice.py"])
        scripts = self.root / "scripts"
        (scripts / "voice.py").unlink()
        scripts.rmdir()
        scripts.symlink_to(external, target_is_directory=True)
        self.approval["allowed_paths"] = ["scripts"]
        with self.assertRaises(WorkspaceRequestBuilderError):
            self._build()
        self.assertEqual([], self.ledger.registrations)

    def test_file_reader_rejects_symlinked_parent_component_without_following_it(self):
        external = Path(self.temp.name) / "external-parent"
        external.mkdir()
        outside_file = external / "voice.py"
        outside_file.write_bytes(self.files["scripts/voice.py"])
        outside_file.chmod(0o644)
        scripts = self.root / "scripts"
        (scripts / "voice.py").unlink()
        scripts.rmdir()
        scripts.symlink_to(external, target_is_directory=True)
        with self.assertRaises(WorkspaceRequestBuilderError):
            self.builder._read_regular_file(scripts / "voice.py", root=self.root)
        self.assertEqual([], self.ledger.registrations)

    def test_unsupported_profile_is_rejected_before_ledger_registration(self):
        with self.assertRaises(WorkspaceRequestBuilderError):
            self.builder(
                target=str(self.root),
                mission={"id": "mission-001", "execution_approval": self.approval},
                checks=["worker_tests"], profiles=["worker-tests"],
                base_revision="c" * 40,
            )
        self.assertEqual([], self.ledger.registrations)


    def test_snapshot_bounds_file_count_before_reading_unbounded_workspace(self):
        for index in range(3):
            (self.root / "scripts" / f"extra_{index}.py").write_bytes(b"")
        with patch("sandbox.firecracker_host.workspace_request_builder._MAX_SNAPSHOT_FILES", 2):
            with patch.object(self.builder, "_read_regular_file", wraps=self.builder._read_regular_file) as reader:
                with self.assertRaisesRegex(WorkspaceRequestBuilderError, "file-count"):
                    self.builder._snapshot(str(self.root), ["scripts"], 1024 * 1024)
                self.assertEqual(2, reader.call_count)

    def test_snapshot_bounds_directory_traversal(self):
        nested = self.root / "scripts" / "one" / "two"
        nested.mkdir(parents=True)
        with patch("sandbox.firecracker_host.workspace_request_builder._MAX_SNAPSHOT_DIRECTORIES", 1):
            with self.assertRaisesRegex(WorkspaceRequestBuilderError, "directory-traversal"):
                self.builder._snapshot(str(self.root), ["scripts"], 1024 * 1024)


    def test_approval_scope_rejects_windows_control_and_credential_paths(self):
        unsafe_paths = [
            "C:/private/source",
            "scripts/" + "\\\\" + "private.py",
            "scripts/" + chr(1) + "hidden.py",
            "scripts/credentials.json",
            "scripts/service-account.json",
            "scripts/firebase-adminsdk-prod.json",
            "scripts/gradle.properties",
            "scripts/signing.mobileprovision",
            "scripts/" + ("a" * 181),
        ]
        for path in unsafe_paths:
            with self.subTest(path=path):
                approval = self._make_approval()
                approval["allowed_paths"] = [path]
                with self.assertRaises(WorkspaceRequestBuilderError):
                    self._build(approval)


if __name__ == "__main__":
    unittest.main()
