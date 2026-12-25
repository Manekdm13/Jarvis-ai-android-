import unittest
from types import SimpleNamespace

from sandbox.firecracker_host.ledger import LedgerBoundBackend
from sandbox.firecracker_host.supervisor import AttemptSupervisor
from scripts.jarvis_firecracker_bootstrap import (
    FirecrackerBootstrapError, configure_firecracker_validation,
)


class _OutputQuarantine:
    def decode_for_workspace(self, **kwargs):
        return {}


class _CredentialAuthority:
    def __init__(self, journal):
        self.revocation_journal = journal

    def provide(self, request):
        return {}

    def run(self, request, vm):
        return {}

    def release(self, request):
        return None


class _HostBackend:
    def __init__(self, output, ledger):
        self.output_quarantiner = output
        self.credential_authority = _CredentialAuthority(ledger)
        self.guest_credential_disk_builder = SimpleNamespace(
            credential_provider=self.credential_authority.provide,
        )
        self.guest_runner = self.credential_authority.run
        self.credential_releaser = self.credential_authority.release
        self.teardown_observer = lambda request, vm: {"verified": True}
        self.receipt_signer = lambda request, output, evidence: {}
        self.receipt_verifier = lambda receipt: True


class FirecrackerBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.ledger = object()
        self.output = _OutputQuarantine()
        self.backend = _HostBackend(self.output, self.ledger)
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
            configure_executor=configured.append,
            now_ms=lambda: 1500,
        )
        self.assertIs(adapter, configured[0])
        self.assertIs(self.ledger, adapter.request_builder.ledger)
        self.assertIs(self.supervisor, adapter.supervisor)

    def test_rejects_a_different_approval_ledger(self):
        with self.assertRaises(FirecrackerBootstrapError):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=object(),
                output_quarantiner=self.output,
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
                configure_executor=lambda _adapter: None,
            )

    def test_rejects_a_different_guest_revocation_journal(self):
        self.backend.credential_authority.revocation_journal = object()
        with self.assertRaisesRegex(FirecrackerBootstrapError, "exact shared durable attempt ledger"):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=self.ledger,
                output_quarantiner=self.output,
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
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
                configure_executor=lambda _adapter: None,
            )


if __name__ == "__main__":
    unittest.main()
