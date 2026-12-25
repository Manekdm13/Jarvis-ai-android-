import hashlib
import os
import ssl
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sandbox.firecracker_host.guest_tls_authority import (
    GuestTLSAuthorityError, PerAttemptGuestTLSAuthority,
)
from sandbox.firecracker_host.ledger import AttemptLedger


_CERT = b"-----BEGIN CERTIFICATE-----\nY2VydA==\n-----END CERTIFICATE-----\n"
_KEY = b"-----BEGIN PRIVATE KEY-----\nZHVtbXkta2V5\n-----END PRIVATE KEY-----\n"


class _FakeContext:
    def __init__(self):
        self.minimum_version = None
        self.loaded = None

    def load_cert_chain(self, **kwargs):
        self.loaded = kwargs


class _FakeTransport:
    calls = []

    def __init__(self, **kwargs):
        self.config = kwargs

    def run(self, **kwargs):
        self.calls.append((self.config, kwargs))
        return {"schema_version": 1, "attempt_id": kwargs["request"]["attempt_id"]}




class _MemoryRevocationJournal:
    def __init__(self):
        self.records = {}

    def begin_guest_revocation(self, attempt_id, workspace_digest):
        existing = self.records.get(attempt_id)
        if existing is not None and existing[0] != workspace_digest:
            raise RuntimeError("pending revocation workspace mismatch")
        if existing is None:
            self.records[attempt_id] = (workspace_digest, "issuing", None)

    def record_pending_guest_revocation(self, attempt_id, workspace_digest, certificate):
        existing = self.records.get(attempt_id)
        if existing is None or existing[0] != workspace_digest:
            raise RuntimeError("attempt has no matching issuance intent")
        if existing[1] == "revoking":
            if existing[2] != certificate:
                raise RuntimeError("attempt already has different pending revocation material")
            return
        self.records[attempt_id] = (workspace_digest, "revoking", certificate)

    def get_pending_guest_revocation(self, attempt_id, workspace_digest):
        existing = self.records.get(attempt_id)
        if existing is None:
            return None
        if existing[0] != workspace_digest:
            raise RuntimeError("pending revocation workspace mismatch")
        if existing[1] == "issuing":
            raise RuntimeError("issuance is not complete")
        return existing[2]

    def list_pending_guest_revocations(self):
        return [
            {
                "attempt_id": attempt_id,
                "workspace_digest": workspace_digest,
                "revocation_state": state,
                "certificate_sha256": (
                    hashlib.sha256(certificate).hexdigest() if certificate is not None else None
                ),
            }
            for attempt_id, (workspace_digest, state, certificate) in self.records.items()
        ]

    def clear_pending_guest_revocation(self, attempt_id, workspace_digest, certificate_sha256):
        existing = self.records.get(attempt_id)
        if existing is None or existing[0] != workspace_digest or existing[1] != "revoking":
            raise RuntimeError("pending revocation record is missing or mismatched")
        if hashlib.sha256(existing[2]).hexdigest() != certificate_sha256:
            raise RuntimeError("pending revocation certificate digest mismatch")
        del self.records[attempt_id]


class GuestTLSAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.ca = self.root / "host-ca.crt"
        self.host_cert = self.root / "host-client.crt"
        self.host_key = self.root / "host-client.key"
        self.ca.write_bytes(_CERT)
        self.host_cert.write_bytes(_CERT)
        self.host_key.write_bytes(_KEY)
        self.ca.chmod(0o444)
        self.host_cert.chmod(0o444)
        self.host_key.chmod(0o600)
        self.issued = []
        self.revoked = []
        _FakeTransport.calls = []

    def tearDown(self):
        self.temp.cleanup()

    def issuer(self, _request):
        self.issued.append(True)
        return {
            "guest.crt": _CERT,
            "guest.key": _KEY,
            "host-ca.crt": _CERT,
            "host-client.crt": _CERT,
        }

    def make_authority(self, issuer=None):
        return PerAttemptGuestTLSAuthority(
            issuer=issuer or self.issuer,
            revoker=lambda request, cert: self.revoked.append((request.attempt_id, cert)),
            revocation_journal=_MemoryRevocationJournal(),
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )

    def test_expected_owner_uid_rejects_boolean_and_negative_values(self):
        for invalid_uid in (True, -1, "0"):
            with self.subTest(invalid_uid=invalid_uid):
                with self.assertRaises(ValueError):
                    PerAttemptGuestTLSAuthority(
                        issuer=self.issuer,
                        revoker=lambda _request, _cert: None,
                        revocation_journal=_MemoryRevocationJournal(),
                        host_ca_cert_path=str(self.ca),
                        host_client_cert_path=str(self.host_cert),
                        host_client_key_path=str(self.host_key),
                        expected_owner_uid=invalid_uid,
                        transport_factory=_FakeTransport,
                    )

    def test_issuer_material_is_shared_by_guest_disk_and_mtls_runner(self):
        authority = self.make_authority()
        request = SimpleNamespace(
            attempt_id="attempt-1",
            workspace_digest="a" * 64,
            command_profile="python-tests",
            limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        material = authority._material(request)
        self.assertEqual(_CERT, material["guest.crt"])
        self.assertEqual(1, len(self.issued))
        context = _FakeContext()
        with patch("sandbox.firecracker_host.guest_tls_authority.ssl.create_default_context",
                   return_value=context) as create_context:
            result = authority.guest_runner(
                request, SimpleNamespace(jail_root="/srv/jailer/firecracker/attempt-1/root")
            )
        create_context.assert_called_once_with(ssl.Purpose.SERVER_AUTH, cafile=str(self.ca))
        self.assertEqual({"schema_version": 1, "attempt_id": "attempt-1"}, result)
        self.assertEqual(str(self.host_cert), context.loaded["certfile"])
        self.assertEqual(str(self.host_key), context.loaded["keyfile"])
        config, call = _FakeTransport.calls[-1]
        self.assertEqual("jarvis-firecracker-guest", config["guest_server_name"])
        self.assertEqual("/srv/jailer/firecracker/attempt-1/root/vsock.sock", call["vsock_uds_path"])
        self.assertEqual(4050, call["guest_port"])
        self.assertEqual("python-tests", call["request"]["command_profile"])
        authority.release(request)
        self.assertEqual([("attempt-1", _CERT)], self.revoked)
        authority._material(request)
        self.assertEqual(2, len(self.issued))

    def test_issuer_rejects_nul_bytes_in_every_guest_credential_field(self):
        request = SimpleNamespace(
            attempt_id="attempt-nul-credential",
            workspace_digest="a" * 64,
            command_profile="python-tests",
            limits={},
        )
        for name in ("guest.crt", "guest.key", "host-ca.crt", "host-client.crt"):
            with self.subTest(field=name):
                malformed = self.issuer(request)
                value = malformed[name]
                malformed[name] = value[:4] + b"\x00" + value[4:]
                authority = self.make_authority(lambda _request, supplied=malformed: supplied)
                with self.assertRaises(GuestTLSAuthorityError):
                    authority._material(request)

    def test_issuer_rejects_guest_private_key_without_matching_pem_footer(self):
        request = SimpleNamespace(
            attempt_id="attempt-malformed-key-footer",
            workspace_digest="b" * 64,
            command_profile="python-tests",
            limits={},
        )
        malformed = self.issuer(request)
        malformed["guest.key"] = b"-----BEGIN PRIVATE KEY-----\nZHVtbXkta2V5\n"
        authority = self.make_authority(lambda _request: malformed)
        with self.assertRaises(GuestTLSAuthorityError):
            authority._material(request)

    def test_attempt_identity_cannot_be_reused_for_another_workspace(self):
        authority = self.make_authority()
        request = SimpleNamespace(
            attempt_id="attempt-1", workspace_digest="a" * 64,
            command_profile="python-tests", limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        authority._material(request)
        changed = SimpleNamespace(
            attempt_id="attempt-1", workspace_digest="b" * 64,
            command_profile="python-tests", limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        with self.assertRaises(GuestTLSAuthorityError):
            authority._material(changed)

    def test_failed_revocation_remains_pending_and_can_be_retried(self):
        issuer_calls = []
        revocation_calls = []

        def issuer(request):
            issuer_calls.append(request.attempt_id)
            return self.issuer(request)

        def revoker(request, certificate):
            revocation_calls.append((request.attempt_id, certificate))
            if len(revocation_calls) == 1:
                raise RuntimeError("temporary revocation backend failure")

        authority = PerAttemptGuestTLSAuthority(
            issuer=issuer,
            revoker=revoker,
            revocation_journal=_MemoryRevocationJournal(),
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        request = SimpleNamespace(
            attempt_id="attempt-revoke-retry",
            workspace_digest="d" * 64,
            command_profile="python-tests",
            limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        authority._material(request)

        with self.assertRaises(GuestTLSAuthorityError):
            authority.release(request)

        # A failed revocation is still pending. Retrying must use the exact
        # original certificate, not silently succeed or issue a replacement.
        authority.release(request)

        self.assertEqual(["attempt-revoke-retry"], issuer_calls)
        self.assertEqual([
            ("attempt-revoke-retry", _CERT),
            ("attempt-revoke-retry", _CERT),
        ], revocation_calls)
        self.assertNotIn("attempt-revoke-retry", authority._issued)

    def test_lost_ca_issuance_response_is_reconciled_after_host_restart(self):
        database_path = str(self.root / "issuance-ledger.sqlite3")
        clock = lambda: 2_000_000
        ledger = AttemptLedger(database_path, clock_ms=clock)
        ledger.register_verified_approval(
            attempt_id="attempt-lost-issuer-response",
            task_id="task-lost-issuer-response",
            approval_scope_digest="a" * 64,
            fencing_token="b" * 64,
            workspace_digest="c" * 64,
        )
        ledger.claim_attempt(
            attempt_id="attempt-lost-issuer-response",
            task_id="task-lost-issuer-response",
            approval_scope_digest="a" * 64,
            fencing_token="b" * 64,
            workspace_digest="c" * 64,
        )
        request = SimpleNamespace(
            attempt_id="attempt-lost-issuer-response",
            workspace_digest="c" * 64,
            command_profile="python-tests",
            limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        issued_by_ca = {}
        issuer_calls = []

        def idempotent_issuer(issuer_request):
            attempt_id = issuer_request.attempt_id
            issuer_calls.append(attempt_id)
            existing = issued_by_ca.get(attempt_id)
            if existing is None:
                existing = {
                    "guest.crt": _CERT,
                    "guest.key": _KEY,
                    "host-ca.crt": _CERT,
                    "host-client.crt": _CERT,
                }
                issued_by_ca[attempt_id] = existing
                # The CA committed issuance, but the host lost the response.
                raise RuntimeError("CA response lost after issuance")
            return existing

        revocation_calls = []

        def fail_once_then_revoke(revoke_request, certificate):
            revocation_calls.append((revoke_request.attempt_id, certificate))
            if len(revocation_calls) == 1:
                raise RuntimeError("temporary CA revoke outage")

        first = PerAttemptGuestTLSAuthority(
            issuer=idempotent_issuer,
            revoker=fail_once_then_revoke,
            revocation_journal=ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        with self.assertRaises(GuestTLSAuthorityError):
            first._material(request)
        self.assertEqual("issuing", ledger.list_pending_guest_revocations()[0]["revocation_state"])
        ledger.close()

        restarted_ledger = AttemptLedger(database_path, clock_ms=clock)
        self.addCleanup(restarted_ledger.close)
        second = PerAttemptGuestTLSAuthority(
            issuer=idempotent_issuer,
            revoker=fail_once_then_revoke,
            revocation_journal=restarted_ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        with self.assertRaises(GuestTLSAuthorityError):
            second.recover_pending_revocations()
        pending = restarted_ledger.list_pending_guest_revocations()
        self.assertEqual("revoking", pending[0]["revocation_state"])
        self.assertEqual(hashlib.sha256(_CERT).hexdigest(), pending[0]["certificate_sha256"])

        third = PerAttemptGuestTLSAuthority(
            issuer=idempotent_issuer,
            revoker=fail_once_then_revoke,
            revocation_journal=restarted_ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        self.assertEqual(1, third.recover_pending_revocations())
        self.assertEqual(["attempt-lost-issuer-response"] * 2, issuer_calls)
        self.assertEqual([
            ("attempt-lost-issuer-response", _CERT),
            ("attempt-lost-issuer-response", _CERT),
        ], revocation_calls)
        self.assertEqual([], restarted_ledger.list_pending_guest_revocations())

    def test_pending_revocation_survives_authority_restart_and_retries_before_acceptance(self):
        database_path = str(self.root / "attempt-ledger.sqlite3")
        clock = lambda: 1_000_000
        ledger = AttemptLedger(database_path, clock_ms=clock)
        ledger.register_verified_approval(
            attempt_id="attempt-restart-revoke",
            task_id="task-restart-revoke",
            approval_scope_digest="a" * 64,
            fencing_token="b" * 64,
            workspace_digest="c" * 64,
        )
        ledger.claim_attempt(
            attempt_id="attempt-restart-revoke",
            task_id="task-restart-revoke",
            approval_scope_digest="a" * 64,
            fencing_token="b" * 64,
            workspace_digest="c" * 64,
        )
        request = SimpleNamespace(
            attempt_id="attempt-restart-revoke",
            workspace_digest="c" * 64,
            command_profile="python-tests",
            limits={
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 30_000,
                "output_bytes": 65_536,
            },
        )
        first = PerAttemptGuestTLSAuthority(
            issuer=self.issuer,
            revoker=lambda _request, _cert: None,
            revocation_journal=ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        first._material(request)
        ledger.close()

        restarted_ledger = AttemptLedger(database_path, clock_ms=clock)
        self.addCleanup(restarted_ledger.close)
        calls = []

        def fail_once_then_revoke(revocation_request, certificate):
            calls.append((revocation_request.attempt_id, certificate))
            if len(calls) == 1:
                raise RuntimeError("transient CA revocation outage")

        def issuer_must_not_run(_request):
            raise AssertionError("recovery must revoke the persisted certificate, not issue a new one")

        second = PerAttemptGuestTLSAuthority(
            issuer=issuer_must_not_run,
            revoker=fail_once_then_revoke,
            revocation_journal=restarted_ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        with self.assertRaises(GuestTLSAuthorityError):
            second.recover_pending_revocations()

        pending = restarted_ledger.list_pending_guest_revocations()
        self.assertEqual(1, len(pending))
        self.assertEqual("attempt-restart-revoke", pending[0]["attempt_id"])

        third = PerAttemptGuestTLSAuthority(
            issuer=issuer_must_not_run,
            revoker=fail_once_then_revoke,
            revocation_journal=restarted_ledger,
            host_ca_cert_path=str(self.ca),
            host_client_cert_path=str(self.host_cert),
            host_client_key_path=str(self.host_key),
            expected_owner_uid=os.geteuid(),
            transport_factory=_FakeTransport,
        )
        self.assertEqual(1, third.recover_pending_revocations())
        self.assertEqual([
            ("attempt-restart-revoke", _CERT),
            ("attempt-restart-revoke", _CERT),
        ], calls)
        self.assertEqual([], restarted_ledger.list_pending_guest_revocations())

    def test_issuer_cannot_replace_host_ca_or_host_client_identity(self):
        def bad_issuer(_request):
            return {
                "guest.crt": _CERT, "guest.key": _KEY,
                "host-ca.crt": b"other CA", "host-client.crt": _CERT,
            }
        authority = self.make_authority(bad_issuer)
        request = SimpleNamespace(attempt_id="attempt-1", workspace_digest="a" * 64)
        with self.assertRaises(GuestTLSAuthorityError):
            authority._material(request)


if __name__ == "__main__":
    unittest.main()
