import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.approval import (
    ApprovalError,
    verify_and_register_owner_approval,
    verify_owner_approval,
)
from sandbox.firecracker_host.ledger import AttemptLedger


class OwnerApprovalTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.ledger = AttemptLedger(
            str(Path(self.temp.name) / "ledger.sqlite3"),
            clock_ms=lambda: 1_000_000,
        )
        self.addCleanup(self.ledger.close)
        self.expected = {
            "expected_owner_id": "owner-1",
            "expected_mission_id": "mission-1",
            "expected_signing_key_id": "owner-ed25519-1",
            "expected_attempt_id": "attempt-1",
            "expected_task_id": "task-1",
            "expected_workspace_digest": "c" * 64,
            "expected_fencing_token": "b" * 64,
            "allowed_command_profiles": {"python-tests", "worker-checks"},
            "now_ms": 1_000_000,
            "signature_verifier": lambda payload, signature, key_id: (
                bool(payload) and signature == "valid-signature" and key_id == "owner-ed25519-1"
            ),
        }

    def approval(self):
        return {
            "schema_version": 1,
            "owner_id": "owner-1",
            "mission_id": "mission-1",
            "attempt_id": "attempt-1",
            "task_id": "task-1",
            "workspace_digest": "c" * 64,
            "fencing_token": "b" * 64,
            "command_profile": "python-tests",
            "allowed_paths": ["worker/src", "worker/test"],
            "resource_limits": {
                "cpu_millis": 2000,
                "memory_bytes": 2 * 1024**3,
                "disk_bytes": 4 * 1024**3,
                "pids": 128,
                "wall_clock_ms": 60_000,
                "output_bytes": 1024 * 1024,
            },
            "network_policy": "deny_all",
            "issued_at_ms": 999_000,
            "expires_at_ms": 1_050_000,
            "signing_key_id": "owner-ed25519-1",
            "signature": "valid-signature",
        }

    def test_valid_owner_approval_is_bound_and_registered(self):
        verified = verify_and_register_owner_approval(
            self.approval(), ledger=self.ledger, **self.expected
        )
        self.assertEqual(verified["owner_id"], "owner-1")
        self.assertEqual(verified["command_profile"], "python-tests")
        self.assertEqual(verified["network_policy"], "deny_all")
        self.assertEqual(self.ledger.get_state("attempt-1"), "received")

    def test_bad_signature_and_wrong_pinned_key_fail_closed(self):
        approval = self.approval()
        with self.assertRaisesRegex(ApprovalError, "signature verification"):
            verify_owner_approval(
                approval,
                **dict(self.expected, signature_verifier=lambda *args: False),
            )
        with self.assertRaisesRegex(ApprovalError, "pinned signing key"):
            verify_owner_approval(
                approval,
                **dict(self.expected, expected_signing_key_id="other-key"),
            )

    def test_wrong_owner_attempt_task_or_workspace_is_rejected(self):
        for key, replacement in (
            ("owner_id", "attacker"),
            ("attempt_id", "attempt-other"),
            ("task_id", "task-other"),
            ("workspace_digest", "d" * 64),
            ("fencing_token", "e" * 64),
        ):
            value = self.approval()
            value[key] = replacement
            with self.subTest(field=key), self.assertRaises(ApprovalError):
                verify_owner_approval(value, **self.expected)

    def test_expired_future_and_overlong_approvals_are_rejected(self):
        cases = (
            {"issued_at_ms": 1_050_000, "expires_at_ms": 1_060_000},
            {"issued_at_ms": 900_000, "expires_at_ms": 999_999},
            {"issued_at_ms": 900_000, "expires_at_ms": 1_600_001},
        )
        for changes in cases:
            value = self.approval()
            value.update(changes)
            with self.subTest(changes=changes), self.assertRaises(ApprovalError):
                verify_owner_approval(value, **self.expected)

    def test_command_profile_network_and_path_are_restricted(self):
        mutations = (
            lambda x: x.update({"command_profile": "arbitrary-shell"}),
            lambda x: x.update({"network_policy": "allow_all"}),
            lambda x: x.update({"allowed_paths": ["../../secrets"]}),
            lambda x: x.update({"allowed_paths": ["worker/src", "WORKER/SRC"]}),
        )
        for mutate in mutations:
            value = self.approval()
            mutate(value)
            with self.assertRaises(ApprovalError):
                verify_owner_approval(value, **self.expected)

    def test_resource_caps_and_exact_schema_are_enforced(self):
        value = self.approval()
        value["resource_limits"]["pids"] = 513
        with self.assertRaises(ApprovalError):
            verify_owner_approval(value, **self.expected)
        value = self.approval()
        value["unexpected"] = "ignored?"
        with self.assertRaises(ApprovalError):
            verify_owner_approval(value, **self.expected)

    def test_invalid_approval_never_enters_the_ledger(self):
        value = self.approval()
        value["signature"] = "forged"
        with self.assertRaises(ApprovalError):
            verify_and_register_owner_approval(
                value, ledger=self.ledger, **self.expected
            )
        self.assertIsNone(self.ledger.get_state("attempt-1"))

    def test_boolean_schema_version_is_rejected(self):
        value = self.approval()
        value["schema_version"] = True
        with self.assertRaises(ApprovalError):
            verify_owner_approval(value, **self.expected)


if __name__ == "__main__":
    unittest.main()
