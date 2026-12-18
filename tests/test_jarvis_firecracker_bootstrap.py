import unittest

from sandbox.firecracker_host.ledger import LedgerBoundBackend
from sandbox.firecracker_host.supervisor import AttemptSupervisor
from scripts.jarvis_firecracker_bootstrap import (
    FirecrackerBootstrapError, configure_firecracker_validation,
)


class _OutputQuarantine:
    def decode_for_workspace(self, **kwargs):
        return {}


class _HostBackend:
    def __init__(self, output):
        self.output_quarantiner = output
        self.credential_releaser = lambda request: None
        self.teardown_observer = lambda request, vm: {"verified": True}
        self.receipt_signer = lambda request, output, evidence: {}
        self.receipt_verifier = lambda receipt: True


class FirecrackerBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.ledger = object()
        self.output = _OutputQuarantine()
        self.backend = _HostBackend(self.output)
        self.supervisor = AttemptSupervisor(LedgerBoundBackend(self.backend, self.ledger))

    def test_installs_adapter_only_with_shared_ledger_and_output_quarantine(self):
        configured = []
        adapter = configure_firecracker_validation(
            supervisor=self.supervisor,
            attempt_ledger=self.ledger,
            output_quarantiner=self.output,
            expected_owner_id="owner-1",
            expected_signing_key_id="owner-key-1",
            signature_verifier=lambda *_args: True,
            _allow_test_backend_for_test=True,
            configure_executor=configured.append,
            now_ms=lambda: 1500,
        )
        self.assertIs(adapter, configured[0])
        self.assertIs(self.ledger, adapter.request_builder.ledger)
        self.assertIs(self.supervisor, adapter.supervisor)

    def test_production_bootstrap_rejects_fake_host_backend(self):
        with self.assertRaisesRegex(FirecrackerBootstrapError, "concrete FirecrackerHostBackend"):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=self.ledger,
                output_quarantiner=self.output,
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
                configure_executor=lambda _adapter: None,
            )

    def test_rejects_a_different_approval_ledger(self):
        with self.assertRaises(FirecrackerBootstrapError):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=object(),
                output_quarantiner=self.output,
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
                _allow_test_backend_for_test=True,
                configure_executor=lambda _adapter: None,
            )

    def test_rejects_a_different_output_quarantine(self):
        with self.assertRaises(FirecrackerBootstrapError):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=self.ledger,
                output_quarantiner=_OutputQuarantine(),
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
                _allow_test_backend_for_test=True,
                configure_executor=lambda _adapter: None,
            )


if __name__ == "__main__":
    unittest.main()
