import os
import tempfile
import threading
import unittest
from pathlib import Path

from sandbox.firecracker_host.ledger import AttemptLedger, LedgerError
from sandbox.firecracker_host.supervisor import AttemptState


class AttemptLedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = str(Path(self.temp.name) / "attempts.sqlite3")
        self.clock = lambda: 123456789
        self.ledger = AttemptLedger(self.path, clock_ms=self.clock)
        self.addCleanup(self.ledger.close)

    def register(self, **overrides):
        values = {
            "attempt_id": "attempt-1",
            "task_id": "task-1",
            "approval_scope_digest": "a" * 64,
            "fencing_token": "b" * 64,
            "workspace_digest": "c" * 64,
        }
        values.update(overrides)
        self.ledger.register_verified_approval(**values)
        return values

    def claim(self, values):
        self.ledger.claim_attempt(
            attempt_id=values["attempt_id"],
            task_id=values["task_id"],
            approval_scope_digest=values["approval_scope_digest"],
            fencing_token=values["fencing_token"],
            workspace_digest=values["workspace_digest"],
        )

    def test_approval_is_durable_and_fencing_token_is_one_time(self):
        values = self.register()
        self.assertEqual(self.ledger.get_state("attempt-1"), AttemptState.RECEIVED.value)
        self.claim(values)
        self.assertEqual(self.ledger.get_state("attempt-1"), AttemptState.CLAIMED.value)
        with self.assertRaisesRegex(LedgerError, "already consumed"):
            self.claim(values)

    def test_token_cannot_be_reused_for_another_attempt(self):
        self.register()
        with self.assertRaisesRegex(LedgerError, "already registered"):
            self.register(attempt_id="attempt-2")

    def test_claim_requires_exact_task_scope_and_workspace(self):
        values = self.register()
        altered = dict(values, workspace_digest="d" * 64)
        with self.assertRaisesRegex(LedgerError, "No exact persisted approval"):
            self.claim(altered)
        self.assertEqual(self.ledger.get_state("attempt-1"), AttemptState.RECEIVED.value)

    def test_lifecycle_transition_uses_compare_and_swap(self):
        values = self.register()
        self.claim(values)
        self.ledger.transition("attempt-1", AttemptState.CLAIMED, AttemptState.STAGED)
        self.assertEqual(self.ledger.get_state("attempt-1"), AttemptState.STAGED.value)
        with self.assertRaisesRegex(LedgerError, "Illegal lifecycle"):
            self.ledger.transition("attempt-1", AttemptState.STAGED, AttemptState.VERIFIED)

    def test_quarantine_is_terminal_and_cannot_overwrite_verified(self):
        values = self.register()
        self.claim(values)
        self.ledger.quarantine("attempt-1")
        self.assertEqual(self.ledger.get_state("attempt-1"), AttemptState.QUARANTINED.value)
        with self.assertRaises(LedgerError):
            self.ledger.quarantine("attempt-1")

    def test_database_permissions_are_private(self):
        self.register()
        self.assertEqual(os.stat(self.path).st_mode & 0o777, 0o600)

    def test_parent_directory_must_be_private(self):
        with tempfile.TemporaryDirectory() as other:
            os.chmod(other, 0o755)
            with self.assertRaisesRegex(LedgerError, "mode 0700"):
                AttemptLedger(str(Path(other) / "unsafe.sqlite3"), clock_ms=self.clock)

    def test_symlink_database_is_rejected(self):
        real = str(Path(self.temp.name) / "real.sqlite3")
        Path(real).touch()
        link = str(Path(self.temp.name) / "linked.sqlite3")
        os.symlink(real, link)
        with self.assertRaisesRegex(LedgerError, "non-symlink"):
            AttemptLedger(link, clock_ms=self.clock)

    def test_dangling_symlink_database_is_rejected(self):
        link = str(Path(self.temp.name) / "dangling.sqlite3")
        os.symlink(str(Path(self.temp.name) / "missing.sqlite3"), link)
        with self.assertRaisesRegex(LedgerError, "non-symlink"):
            AttemptLedger(link, clock_ms=self.clock)


if __name__ == "__main__":
    unittest.main()
