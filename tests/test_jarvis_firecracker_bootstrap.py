import unittest

from sandbox.firecracker_host.host_backend import FirecrackerHostBackend
from sandbox.firecracker_host.ledger import AttemptLedger, LedgerBoundBackend
from sandbox.firecracker_host.output_quarantine import OutputQuarantiner
from sandbox.firecracker_host.supervisor import AttemptSupervisor
from scripts.jarvis_firecracker_bootstrap import (
    FirecrackerBootstrapError, configure_firecracker_validation,
)


class _TestLedger(AttemptLedger):
    def list_unresolved_attempts(self):
        return []


class _TestOutputQuarantine(OutputQuarantiner):
    def decode_for_workspace(self, **kwargs):
        return {}


class _TestHostBackend(FirecrackerHostBackend):
    pass


class _FakeHostBackend:
    def __init__(self, output):
        self.output_quarantiner = output
        self.credential_releaser = lambda request: None
        self.teardown_observer = lambda request, vm: {"verified": True}
        self.receipt_signer = lambda request, output, evidence: {}
        self.receipt_verifier = lambda receipt: True


class FirecrackerBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.ledger = object.__new__(_TestLedger)
        self.output = object.__new__(_TestOutputQuarantine)
        self.backend = object.__new__(_TestHostBackend)
        self.backend.output_quarantiner = self.output
        self.backend.credential_releaser = lambda request: None
        self.backend.teardown_observer = lambda request, vm: {"verified": True}
        self.backend.receipt_signer = lambda request, output, evidence: {}
        self.backend.receipt_verifier = lambda receipt: True
        self.supervisor = AttemptSupervisor(LedgerBoundBackend(self.backend, self.ledger))

    def configure(self, **overrides):
        values = dict(
            supervisor=self.supervisor,
            attempt_ledger=self.ledger,
            output_quarantiner=self.output,
            expected_owner_id="owner-1",
            expected_signing_key_id="owner-key-1",
            signature_verifier=lambda *_args: True,
            configure_executor=lambda _adapter: None,
            now_ms=lambda: 1500,
        )
        values.update(overrides)
        return configure_firecracker_validation(**values)

    def test_installs_adapter_only_with_concrete_backend_and_shared_dependencies(self):
        configured = []
        adapter = self.configure(configure_executor=configured.append)
        self.assertIs(adapter, configured[0])
        self.assertIs(self.ledger, adapter.request_builder.ledger)
        self.assertIs(self.supervisor, adapter.supervisor)

    def test_rejects_fake_host_backend_without_any_test_bypass(self):
        fake = _FakeHostBackend(self.output)
        supervisor = AttemptSupervisor(LedgerBoundBackend(fake, self.ledger))
        with self.assertRaisesRegex(FirecrackerBootstrapError, "concrete FirecrackerHostBackend"):
            self.configure(supervisor=supervisor)

    def test_rejects_a_different_approval_ledger(self):
        with self.assertRaisesRegex(FirecrackerBootstrapError, "share the exact attempt ledger"):
            self.configure(attempt_ledger=object())

    def test_rejects_a_different_output_quarantine(self):
        other = object.__new__(_TestOutputQuarantine)
        with self.assertRaisesRegex(FirecrackerBootstrapError, "share one output quarantine"):
            self.configure(output_quarantiner=other)

    def test_blocks_startup_when_prior_attempt_is_unresolved(self):
        class _UnresolvedLedger(_TestLedger):
            def list_unresolved_attempts(self):
                return [{"attempt_id": "attempt-123", "state": "quarantined"}]
        ledger = object.__new__(_UnresolvedLedger)
        supervisor = AttemptSupervisor(LedgerBoundBackend(self.backend, ledger))
        with self.assertRaisesRegex(FirecrackerBootstrapError, "unresolved prior attempts"):
            self.configure(supervisor=supervisor, attempt_ledger=ledger)


if __name__ == "__main__":
    unittest.main()
