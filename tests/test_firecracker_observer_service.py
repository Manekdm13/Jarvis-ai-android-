import base64
import json
import os
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

from sandbox.firecracker_host.independent_observer import IndependentTeardownObserver
from sandbox.firecracker_host.observer_service import (
    OpenSSLEd25519,
    ObserverAttestationClient,
    ObserverAttestationService,
    ObserverServiceError,
    _peer_credentials,
    _read_frame,
    _write_frame,
)
from sandbox.firecracker_host.supervisor import TeardownEvidence


class FakeObserver:
    def observe(self, **kwargs):
        return TeardownEvidence(True, True, True, True, True, True,
                                "host-observer-unqualified", kwargs["attempt_id"])


class ObserverAttestationServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.private = root / "observer-private.pem"
        self.public = root / "observer-public.pem"
        subprocess.run(
            ["/usr/bin/openssl", "genpkey", "-algorithm", "ED25519", "-out", str(self.private)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        os.chmod(self.private, 0o600)
        subprocess.run(
            ["/usr/bin/openssl", "pkey", "-in", str(self.private), "-pubout", "-out", str(self.public)],
            check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        os.chmod(self.public, 0o644)
        self.signer = OpenSSLEd25519(private_key=str(self.private))
        self.verifier = OpenSSLEd25519(public_key=str(self.public))
        self.clock = 1_800_000_000_000
        self.service = ObserverAttestationService(
            FakeObserver(), self.signer, observer_id="jarvis-observer-prod",
            expected_peer_uid=os.geteuid(), clock_ms=lambda: self.clock,
        )

    def tearDown(self):
        self.temp.cleanup()

    def request(self):
        return {
            "schema_version": 1,
            "nonce": "a" * 64,
            "attempt_id": "attempt-123",
            "netns_name": "jv-attempt-123",
            "tap_name": "jvtattempt",
            "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-123",
            "jail_root": "/srv/jailer/firecracker/attempt-123/root",
            "netns_inode": 4026533001,
        }

    def test_signed_observer_attestation_round_trips_over_peer_credentialled_ipc(self):
        socket_path = str(Path(self.temp.name) / "observer.sock")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(socket_path)
        server.listen(1)
        errors = []

        def serve_one():
            try:
                connection, _ = server.accept()
                with connection:
                    _, peer_uid, _ = _peer_credentials(connection)
                    response = self.service.handle_request(peer_uid, _read_frame(connection))
                    _write_frame(connection, response)
            except Exception as exc:
                errors.append(exc)
            finally:
                server.close()

        thread = threading.Thread(target=serve_one, daemon=True)
        thread.start()
        client = ObserverAttestationClient(
            socket_path, self.verifier, expected_server_uid=os.geteuid(),
            expected_observer_id="jarvis-observer-prod", clock_ms=lambda: self.clock,
        )
        evidence, attestation = client.observe(
            SimpleNamespace(attempt_id="attempt-123"),
            {
                "netns_name": "jv-attempt-123",
                "tap_name": "jvtattempt",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-123",
                "jail_root": "/srv/jailer/firecracker/attempt-123/root",
                "netns_inode": 4026533001,
            },
        )
        thread.join(timeout=3)
        self.assertFalse(thread.is_alive())
        self.assertEqual([], errors)
        self.assertTrue(evidence.complete("attempt-123"))
        self.assertEqual("jarvis-observer-prod", evidence.observer_id)
        self.assertTrue(client.verify_attestation(evidence, attestation))
        self.assertFalse(client.verify_attestation(evidence, attestation), "attestation nonce must be one-use")

    def test_rejects_wrong_peer_uid_before_observation(self):
        raw = json.dumps(self.request()).encode()
        with self.assertRaisesRegex(ObserverServiceError, "caller UID"):
            self.service.handle_request(os.geteuid() + 1, raw)

    def test_rejects_duplicate_json_fields(self):
        raw = b'{"schema_version":1,"schema_version":1}'
        with self.assertRaisesRegex(ObserverServiceError, "Duplicate"):
            self.service.handle_request(os.geteuid(), raw)

    def test_rejects_invalid_nonce_and_unknown_request_fields(self):
        request = self.request()
        request["nonce"] = "not-a-nonce"
        with self.assertRaisesRegex(ObserverServiceError, "nonce"):
            self.service.handle_request(os.geteuid(), json.dumps(request).encode())
        request = self.request()
        request["allow_shell"] = True
        with self.assertRaisesRegex(ObserverServiceError, "schema"):
            self.service.handle_request(os.geteuid(), json.dumps(request).encode())

    def test_rejects_modified_attestation_and_replay(self):
        response = self.service.handle_request(os.geteuid(), json.dumps(self.request()).encode())
        unsigned = {key: value for key, value in response.items() if key != "signature"}
        signature = base64.b64decode(response["signature"])
        self.assertTrue(self.verifier.verify(
            json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
            signature,
        ))
        unsigned["evidence"]["cgroup_empty"] = False
        self.assertFalse(self.verifier.verify(
            json.dumps(unsigned, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(),
            signature,
        ))

    def test_private_key_must_be_private_and_owned_by_observer(self):
        os.chmod(self.private, 0o644)
        with self.assertRaisesRegex(ObserverServiceError, "mode"):
            OpenSSLEd25519(private_key=str(self.private))


if __name__ == "__main__":
    unittest.main()
