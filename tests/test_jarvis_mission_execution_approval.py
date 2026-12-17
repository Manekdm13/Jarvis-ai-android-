import tempfile
import time
import unittest
from pathlib import Path

from scripts import jarvis_engineering_mission_ledger as ledger


class MissionExecutionApprovalLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.mission = ledger.create_mission(
            "mission-001",
            "Improve specialist execution securely",
            [{"id": "specialist-voice", "title": "Validate voice specialist"}],
            approved_by_user=True,
            root=self.root,
            authorization={
                "allowed_paths": ["scripts", "tests"],
                "max_changed_files": 20,
                "max_build_minutes": 5,
            },
        )
        now = int(time.time() * 1000)
        self.approval = {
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

    def tearDown(self):
        self.temp.cleanup()

    def test_attaches_short_lived_owner_grant_with_revision_evidence(self):
        result = ledger.attach_execution_approval(
            "mission-001", self.approval,
            expected_revision=self.mission["revision"], root=self.root,
        )
        self.assertEqual(2, result["revision"])
        self.assertEqual(self.approval, result["execution_approval"])
        self.assertEqual("execution_approval_attached", result["history"][-1]["event"])
        loaded = ledger.load_mission("mission-001", self.root)
        self.assertEqual(self.approval, loaded["execution_approval"])

    def test_rejects_stale_revision_and_unexpired_overwrite(self):
        result = ledger.attach_execution_approval(
            "mission-001", self.approval,
            expected_revision=self.mission["revision"], root=self.root,
        )
        with self.assertRaises(ledger.LedgerError):
            ledger.attach_execution_approval(
                "mission-001", self.approval,
                expected_revision=self.mission["revision"], root=self.root,
            )
        with self.assertRaises(ledger.LedgerError):
            ledger.attach_execution_approval(
                "mission-001", self.approval,
                expected_revision=result["revision"], root=self.root,
            )

    def test_rejects_expired_or_noncanonical_approval(self):
        expired = dict(self.approval)
        expired["issued_at_ms"] = int(time.time() * 1000) - 120_000
        expired["expires_at_ms"] = int(time.time() * 1000) - 1
        with self.assertRaises(ledger.LedgerError):
            ledger.attach_execution_approval(
                "mission-001", expired,
                expected_revision=self.mission["revision"], root=self.root,
            )
        extra = dict(self.approval, arbitrary=True)
        with self.assertRaises(ledger.LedgerError):
            ledger.attach_execution_approval(
                "mission-001", extra,
                expected_revision=self.mission["revision"], root=self.root,
            )


if __name__ == "__main__":
    unittest.main()
