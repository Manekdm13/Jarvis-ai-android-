import unittest
from unittest.mock import patch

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

    def test_loads_owner_identity_from_root_pinned_config(self):
        class PinnedVerifier:
            owner_id = "jarvis-owner-primary"
            signing_key_id = "jarvis-owner-p256-pinned-test"

            def __call__(self, payload, signature, key_id):
                return bool(payload) and bool(signature) and key_id == self.signing_key_id

        verifier = PinnedVerifier()
        configured = []
        with patch(
            "scripts.jarvis_firecracker_bootstrap.load_pinned_owner_signature_verifier",
            return_value=verifier,
        ) as load_pin:
            adapter = configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=self.ledger,
                output_quarantiner=self.output,
                owner_key_config_path="/etc/jarvis-host/owner-key.json",
                configure_executor=configured.append,
            )

        load_pin.assert_called_once_with("/etc/jarvis-host/owner-key.json")
        self.assertIs(adapter, configured[0])
        self.assertIs(verifier, adapter.request_builder.signature_verifier)
        self.assertEqual("jarvis-owner-primary", adapter.request_builder.expected_owner_id)
        self.assertEqual("jarvis-owner-p256-pinned-test", adapter.request_builder.expected_signing_key_id)

    def test_rejects_owner_identity_that_disagrees_with_root_pin(self):
        class PinnedVerifier:
            owner_id = "jarvis-owner-primary"
            signing_key_id = "jarvis-owner-p256-pinned-test"

            def __call__(self, payload, signature, key_id):
                return True

        with patch(
            "scripts.jarvis_firecracker_bootstrap.load_pinned_owner_signature_verifier",
            return_value=PinnedVerifier(),
        ):
            with self.assertRaises(FirecrackerBootstrapError):
                configure_firecracker_validation(
                    supervisor=self.supervisor,
                    attempt_ledger=self.ledger,
                    output_quarantiner=self.output,
                    owner_key_config_path="/etc/jarvis-host/owner-key.json",
                    expected_owner_id="untrusted-owner",
                    configure_executor=lambda _adapter: None,
                )

    def test_rejects_injected_verifier_when_root_pin_is_also_selected(self):
        with self.assertRaises(FirecrackerBootstrapError):
            configure_firecracker_validation(
                supervisor=self.supervisor,
                attempt_ledger=self.ledger,
                output_quarantiner=self.output,
                expected_owner_id="owner-1",
                expected_signing_key_id="owner-key-1",
                signature_verifier=lambda *_args: True,
                owner_key_config_path="/etc/jarvis-host/owner-key.json",
                configure_executor=lambda _adapter: None,
            )


if __name__ == "__main__":
    unittest.main()
