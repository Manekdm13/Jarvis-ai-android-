import json
import os
import socket
import struct
import unittest

from sandbox.firecracker_host.observer_service import (
    ObserverServiceError, ObserverUnixService, _qualified_observer_id,
)
from sandbox.firecracker_host.observer_client import ObserverUnixClient
from sandbox.firecracker_host.supervisor import TeardownEvidence


class _Observer:
    def observe(self, **kwargs):
        attempt_id = kwargs["attempt_id"]
        return TeardownEvidence(True, True, True, True, True, True,
                                "host-observer-unqualified", attempt_id)


def _frame(value):
    raw = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return struct.pack("!I", len(raw)) + raw


def _read_frame(sock):
    size = struct.unpack("!I", sock.recv(4))[0]
    raw = bytearray()
    while len(raw) < size:
        raw.extend(sock.recv(size - len(raw)))
    return json.loads(raw)


class ObserverServiceTests(unittest.TestCase):
    def test_service_checks_peer_credentials_and_signs_nonce_bound_evidence(self):
        client_sock, server_sock = socket.socketpair()
        try:
            request = {
                "schema_version": 1,
                "attempt_id": "attempt-1",
                "netns_name": "jarvis-attempt-1",
                "tap_name": "tapjarvis1",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-1",
                "jail_root": "/var/lib/jarvis/jail/attempt-1/root",
                "nonce": "a" * 64,
            }
            client_sock.sendall(_frame(request))
            signed_payloads = []
            service = ObserverUnixService(
                socket_path="/tmp/not-used.sock",
                observer=_Observer(),
                signer=lambda payload: signed_payloads.append(payload) or "detached-test-signature",
                allowed_peer_uid=os.getuid(),
                socket_gid=os.getgid(),
                observer_id="observer-test-01",
            )
            service._handle(server_sock)
            response = _read_frame(client_sock)
            self.assertEqual("observer-test-01", response["observer_id"])
            self.assertEqual(request["nonce"], response["nonce"])
            self.assertEqual("detached-test-signature", response["signature"])
            self.assertEqual(1, len(signed_payloads))
            unsigned = {key: value for key, value in response.items()
                        if key not in {"signature", "signing_key_id"}}
            self.assertEqual(signed_payloads[0], json.dumps(
                unsigned, sort_keys=True, separators=(",", ":")
            ).encode())
        finally:
            client_sock.close()
            server_sock.close()

    def test_production_observer_identity_rejects_placeholder_and_accepts_provisioned_id(self):
        self.assertEqual("observer-prod-01", _qualified_observer_id("observer-prod-01"))
        for value in ("", "host-observer-unqualified", "x" * 129):
            with self.subTest(value=value), self.assertRaises(ObserverServiceError):
                _qualified_observer_id(value)

    def test_boolean_schema_version_is_rejected(self):
        client_sock, server_sock = socket.socketpair()
        try:
            client_sock.sendall(_frame({
                "schema_version": True,
                "attempt_id": "attempt-1",
                "netns_name": "jarvis-attempt-1",
                "tap_name": "tapjarvis1",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-1",
                "jail_root": "/var/lib/jarvis/jail/attempt-1/root",
                "nonce": "a" * 64,
            }))
            service = ObserverUnixService(
                socket_path="/tmp/not-used.sock",
                observer=_Observer(),
                signer=lambda payload: "signature",
                allowed_peer_uid=os.getuid(),
                socket_gid=os.getgid(),
            )
            with self.assertRaises(Exception):
                service._handle(server_sock)
        finally:
            client_sock.close()
            server_sock.close()


if __name__ == "__main__":
    unittest.main()
