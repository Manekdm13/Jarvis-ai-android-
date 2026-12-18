import unittest
from contextlib import ExitStack, contextmanager
from unittest.mock import patch

from sandbox.firecracker_host.ledger import LedgerBoundBackend
from sandbox.firecracker_host.supervisor import AttemptSupervisor
from scripts.jarvis_firecracker_bootstrap import (
    FirecrackerBootstrapError, configure_firecracker_validation,
)


class _TestLedger:
    def __init__(self, unresolved=None):
        self.unresolved = unresolved or []

    def list_unresolved_attempts(self):
        return list(self.unresolved)


class _TestOutputQuarantine:
    def decode_for_workspace(self, **kwargs):
        return {}


class _TestHostBackend:
    def __init__(self, output):
        self.output_quarantiner = output
        self.credential_releaser = lambda request: None
        self.teardown_observer = lambda request, vm: {"verified": True}
        self.receipt_signer = lambda request, output, evidence: {}
        self.receipt_verifier = lambda receipt: True


class _FakeHostBackend:
    def __init__(self, output):
        self.output_quarantiner = output
        self.credential_releaser = lambda request: None
        self.teardown_observer = lambda request, vm: {"verified": True}
        self.receipt_signer = lambda request, output, evidence: {}
        self.receipt_verifier = lambda receipt: True


class FirecrackerBootstrapTests(unittest.TestCase):
    @contextmanager
    def patched_production_types(self):
        with ExitStack() as stack:
            stack.enter_context(patch(
                "sandbox.firecracker_host.host_backend.FirecrackerHostBackend", _TestHostBackend
            ))
            stack.enter_context(patch(
                "sandbox.firecracker_host.ledger.AttemptLedger", _TestLedger
            ))
            stack.enter_context(patch(
                "scripts.jarvis_firecracker_bootstrap.OutputQuarantiner", _TestOutputQuarantine
            ))
            yield

    def setUp(self):
        self.ledger = _TestLedger()
        self.output = _TestOutputQuarantine()
        self.backend = _TestHostBackend(self.output)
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

    def test_installs_adapter_only_with_exact_concrete_dependencies(self):
        configured = []
        with self.patched_production_types():
            adapter = self.configure(configure_executor=configured.append)
        self.assertIs(adapter, configured[0])
        self.assertIs(self.ledger, adapter.request_builder.ledger)
        self.assertIs(self.supervisor, adapter.supervisor)

    def test_rejects_fake_host_backend_without_any_test_bypass(self):
        fake = _FakeHostBackend(self.output)
        supervisor = AttemptSupervisor(LedgerBoundBackend(fake, self.ledger))
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "concrete FirecrackerHostBackend"):
                self.configure(supervisor=supervisor)

    def test_rejects_subclass_attempt_ledger(self):
        class _DerivedLedger(_TestLedger):
            pass
        ledger = _DerivedLedger()
        supervisor = AttemptSupervisor(LedgerBoundBackend(self.backend, ledger))
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "durable SQLite AttemptLedger"):
                self.configure(supervisor=supervisor, attempt_ledger=ledger)

    def test_rejects_subclass_output_quarantine(self):
        class _DerivedOutput(_TestOutputQuarantine):
            pass
        output = _DerivedOutput()
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "immutable host OutputQuarantiner"):
                self.configure(output_quarantiner=output)

    def test_rejects_subclass_supervisor_and_ledger_wrapper(self):
        class _DerivedSupervisor(AttemptSupervisor):
            pass
        class _DerivedLedgerBackend(LedgerBoundBackend):
            pass
        with self.assertRaisesRegex(FirecrackerBootstrapError, "concrete AttemptSupervisor"):
            self.configure(supervisor=_DerivedSupervisor(self.backend))
        derived_backend = _DerivedLedgerBackend(self.backend, self.ledger)
        with self.assertRaisesRegex(FirecrackerBootstrapError, "durable one-time LedgerBoundBackend"):
            self.configure(supervisor=AttemptSupervisor(derived_backend))

    def test_rejects_subclass_backend_override(self):
        class _DerivedHostBackend(_TestHostBackend):
            pass
        derived = _DerivedHostBackend(self.output)
        supervisor = AttemptSupervisor(LedgerBoundBackend(derived, self.ledger))
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "concrete FirecrackerHostBackend"):
                self.configure(supervisor=supervisor)

    def test_rejects_a_different_approval_ledger(self):
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "share the exact attempt ledger"):
                self.configure(attempt_ledger=_TestLedger())

    def test_rejects_a_different_output_quarantine(self):
        other = _TestOutputQuarantine()
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "share one output quarantine"):
                self.configure(output_quarantiner=other)

    def test_blocks_startup_when_prior_attempt_is_unresolved(self):
        ledger = _TestLedger([{"attempt_id": "attempt-123", "state": "quarantined"}])
        supervisor = AttemptSupervisor(LedgerBoundBackend(self.backend, ledger))
        with self.patched_production_types():
            with self.assertRaisesRegex(FirecrackerBootstrapError, "unresolved prior attempts"):
                self.configure(supervisor=supervisor, attempt_ledger=ledger)


if __name__ == "__main__":
    unittest.main()
