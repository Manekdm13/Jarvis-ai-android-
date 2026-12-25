import hashlib
import os
import tempfile
import threading
import unittest
from pathlib import Path

from sandbox.firecracker_host.ledger import AttemptLedger, LedgerBoundBackend, LedgerError
from sandbox.firecracker_host.supervisor import (
    AttemptRequest, AttemptState, AttemptSupervisor, SupervisorError, TeardownEvidence,
)



class HostBackendStub:
    def __init__(self, *, fail_claim=False, fail_launch=False, valid_receipt=True):
        self.fail_claim = fail_claim
        self.fail_launch = fail_launch
        self.valid_receipt = valid_receipt
        self.calls = []

    def claim_attempt(self, request):
        self.calls.append("claim")
        if self.fail_claim:
            raise RuntimeError("claim rejected")

    def stage_workspace(self, request):
        self.calls.append("stage")
        return "/private/staged"

    def create_resource_boundary(self, request, staged_path):
        self.calls.append("confine")
        return "boundary-1"

    def launch_firecracker(self, request, staged_path, boundary_id):
        self.calls.append("launch")
        if self.fail_launch:
            raise RuntimeError("launch failed")
        return "vm-1"

    def await_guest_completion(self, request, vm_id):
        self.calls.append("guest")
        return {"exit_code": 0}

    def quarantine_outputs(self, request, output):
        self.calls.append("outputs")
        return {"files": []}

    def terminate_attempt(self, request, vm_id, boundary_id):
        self.calls.append("terminate")

    def independently_observe_teardown(self, request):
        self.calls.append("observe")
        return TeardownEvidence(True, True, True, True, True, True, "observer-1", request.attempt_id)

    def sign_execution_receipt(self, request, output, evidence):
        self.calls.append("sign")
        return {"signature": "test-only"}

    def verify_execution_receipt(self, request, receipt):
        self.calls.append("verify_receipt")
        return self.valid_receipt

    def quarantine_attempt(self, request, reason):
        self.calls.append("quarantine")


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

    def test_guest_certificate_revocation_record_survives_ledger_restart(self):
        values = self.register()
        self.claim(values)
        certificate = (
            b"-----BEGIN CERTIFICATE-----\\n"
            b"cGVyc2lzdGVudC1ndWVzdC1jZXJ0\\n"
            b"-----END CERTIFICATE-----\\n"
        )
        self.ledger.record_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], certificate,
        )
        self.assertEqual(
            certificate,
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )
        self.ledger.close()

        restarted = AttemptLedger(self.path, clock_ms=self.clock)
        self.addCleanup(restarted.close)
        pending = restarted.list_pending_guest_revocations()
        self.assertEqual(1, len(pending))
        self.assertEqual(values["attempt_id"], pending[0]["attempt_id"])
        self.assertEqual(values["workspace_digest"], pending[0]["workspace_digest"])
        self.assertEqual(
            hashlib.sha256(certificate).hexdigest(),
            pending[0]["certificate_sha256"],
        )
        self.assertEqual(
            certificate,
            restarted.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )

    def test_guest_certificate_revocation_record_is_bound_to_attempt_workspace_and_digest(self):
        values = self.register()
        self.claim(values)
        certificate = b"-----BEGIN CERTIFICATE-----\\nY2VydA==\\n-----END CERTIFICATE-----\\n"
        digest = hashlib.sha256(certificate).hexdigest()
        self.ledger.record_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], certificate,
        )
        with self.assertRaisesRegex(LedgerError, "workspace"):
            self.ledger.get_pending_guest_revocation(values["attempt_id"], "d" * 64)
        with self.assertRaisesRegex(LedgerError, "already exists|different"):
            self.ledger.record_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
                b"-----BEGIN CERTIFICATE-----\\nb3RoZXI=\\n-----END CERTIFICATE-----\\n",
            )
        with self.assertRaisesRegex(LedgerError, "digest"):
            self.ledger.clear_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"], "0" * 64,
            )
        self.assertEqual(
            certificate,
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )
        self.ledger.clear_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], digest,
        )
        self.assertIsNone(
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            )
        )
        self.assertEqual([], self.ledger.list_pending_guest_revocations())

    def test_guest_certificate_revocation_record_survives_ledger_restart(self):
        values = self.register()
        self.claim(values)
        certificate = (
            b"-----BEGIN CERTIFICATE-----\\n"
            b"cGVyc2lzdGVudC1ndWVzdC1jZXJ0\\n"
            b"-----END CERTIFICATE-----\\n"
        )
        self.ledger.record_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], certificate,
        )
        self.assertEqual(
            certificate,
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )
        self.ledger.close()

        restarted = AttemptLedger(self.path, clock_ms=self.clock)
        self.addCleanup(restarted.close)
        pending = restarted.list_pending_guest_revocations()
        self.assertEqual(1, len(pending))
        self.assertEqual(values["attempt_id"], pending[0]["attempt_id"])
        self.assertEqual(values["workspace_digest"], pending[0]["workspace_digest"])
        self.assertEqual(
            hashlib.sha256(certificate).hexdigest(),
            pending[0]["certificate_sha256"],
        )
        self.assertEqual(
            certificate,
            restarted.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )

    def test_guest_certificate_revocation_record_is_bound_to_attempt_workspace_and_digest(self):
        values = self.register()
        self.claim(values)
        certificate = b"-----BEGIN CERTIFICATE-----\\nY2VydA==\\n-----END CERTIFICATE-----\\n"
        digest = hashlib.sha256(certificate).hexdigest()
        self.ledger.record_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], certificate,
        )
        with self.assertRaisesRegex(LedgerError, "workspace"):
            self.ledger.get_pending_guest_revocation(values["attempt_id"], "d" * 64)
        with self.assertRaisesRegex(LedgerError, "already exists|different"):
            self.ledger.record_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
                b"-----BEGIN CERTIFICATE-----\\nb3RoZXI=\\n-----END CERTIFICATE-----\\n",
            )
        with self.assertRaisesRegex(LedgerError, "digest"):
            self.ledger.clear_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"], "0" * 64,
            )
        self.assertEqual(
            certificate,
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            ),
        )
        self.ledger.clear_pending_guest_revocation(
            values["attempt_id"], values["workspace_digest"], digest,
        )
        self.assertIsNone(
            self.ledger.get_pending_guest_revocation(
                values["attempt_id"], values["workspace_digest"],
            )
        )
        self.assertEqual([], self.ledger.list_pending_guest_revocations())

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

    def make_request(self):
        return AttemptRequest(
            attempt_id="attempt-1",
            task_id="task-1",
            approval_scope_digest="a" * 64,
            fencing_token="b" * 64,
            workspace_digest="c" * 64,
            manifest={},
            allowed_paths=["scripts", "tests"],
            payloads={},
            command_profile="test-profile",
            limits={"cpu_millis": 1000},
        )

    def test_ledger_bound_backend_persists_verified_lifecycle(self):
        values = self.register()
        backend = HostBackendStub()
        wrapped = LedgerBoundBackend(backend, self.ledger)

        result = AttemptSupervisor(wrapped).run(self.make_request())

        self.assertEqual(result["state"], AttemptState.VERIFIED.value)
        self.assertEqual(self.ledger.get_state(values["attempt_id"]), AttemptState.VERIFIED.value)
        self.assertLess(backend.calls.index("observe"), backend.calls.index("sign"))
        self.assertLess(backend.calls.index("sign"), backend.calls.index("verify_receipt"))

    def test_ledger_bound_backend_quarantines_failed_launch(self):
        values = self.register()
        backend = HostBackendStub(fail_launch=True)
        wrapped = LedgerBoundBackend(backend, self.ledger)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            AttemptSupervisor(wrapped).run(self.make_request())

        self.assertEqual(self.ledger.get_state(values["attempt_id"]), AttemptState.QUARANTINED.value)
        self.assertIn("terminate", backend.calls)
        self.assertNotIn("sign", backend.calls)

    def test_rejected_claim_does_not_enter_resource_teardown(self):
        values = self.register()
        backend = HostBackendStub(fail_claim=True)
        wrapped = LedgerBoundBackend(backend, self.ledger)

        with self.assertRaisesRegex(RuntimeError, "claim rejected"):
            AttemptSupervisor(wrapped).run(self.make_request())

        self.assertEqual(self.ledger.get_state(values["attempt_id"]), AttemptState.QUARANTINED.value)
        self.assertEqual(backend.calls, ["claim"])

    def test_invalid_receipt_is_quarantined_not_persisted_as_verified(self):
        values = self.register()
        backend = HostBackendStub(valid_receipt=False)
        wrapped = LedgerBoundBackend(backend, self.ledger)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            AttemptSupervisor(wrapped).run(self.make_request())

        self.assertEqual(self.ledger.get_state(values["attempt_id"]), AttemptState.QUARANTINED.value)
        self.assertNotIn("verified", self.ledger.get_state(values["attempt_id"]))


if __name__ == "__main__":
    unittest.main()
