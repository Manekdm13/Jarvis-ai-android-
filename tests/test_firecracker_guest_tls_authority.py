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
