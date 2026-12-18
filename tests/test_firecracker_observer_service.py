import json
import os
import socket
import struct
import unittest

from sandbox.firecracker_host.observer_service import ObserverUnixService
from sandbox.firecracker_host.observer_client import ObserverUnixClient
from sandbox.firecracker_host.supervisor import TeardownEvidence


class _Observer:
    observer_id = "jarvis-host-observer-test0001"

    def observe(self, **kwargs):
        attempt_id = kwargs["attempt_id"]
        return TeardownEvidence(True, True, True, True, True, True,
                                self.observer_id, attempt_id)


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
                "schema_version": 2,
                "attempt_id": "attempt-1",
                "netns_name": "jarvis-attempt-1",
                "netns_inode": 888,
                "mount_namespace_inode": 777,
                "tap_name": "tapjarvis1",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-1",
                "jail_root": "/var/lib/jarvis/jail/attempt-1/root",
                "vm_pid": 1234,
                "vm_start_time_ticks": 987654,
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
                observer_id=_Observer.observer_id,
            )
            service._handle(server_sock)
            response = _read_frame(client_sock)
            self.assertEqual(_Observer.observer_id, response["observer_id"])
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

    def test_service_rejects_mismatched_observer_identity(self):
        with self.assertRaisesRegex(Exception, "does not match"):
            ObserverUnixService(
                socket_path="/tmp/not-used.sock",
                observer=_Observer(),
                signer=lambda payload: "signature",
                allowed_peer_uid=os.getuid(),
                socket_gid=os.getgid(),
                observer_id="jarvis-host-observer-other0001",
            )

    def test_systemd_unit_requires_explicit_provisioned_observer_identity(self):
        unit = __import__("pathlib").Path(
            "sandbox/firecracker_host/systemd/jarvis-firecracker-observer.service"
        ).read_text(encoding="utf-8")
        self.assertIn("EnvironmentFile=/etc/jarvis-observer/observer.env", unit)
        self.assertIn("--observer-id ${JARVIS_OBSERVER_ID}", unit)

    def test_client_rejects_unqualified_observer_identity(self):
        with self.assertRaisesRegex(Exception, "deployment-specific"):
            ObserverUnixClient(
                expected_observer_id="host-observer-unqualified",
                expected_signing_key_id="observer-ed25519-v1",
                signature_verifier=lambda *_args: True,
            )

    def test_proc_inspection_requires_cap_sys_ptrace(self):
        from sandbox.firecracker_host.observer_service import (
            ObserverServiceError, require_proc_inspection_capability,
        )
        with self.assertRaisesRegex(ObserverServiceError, "CAP_SYS_PTRACE"):
            require_proc_inspection_capability("Name: observer\nCapEff: 0000000000000000\n")
        require_proc_inspection_capability(
            "Name: observer\nCapEff: 0000000000080000\n"
        )

    def test_service_rejects_boolean_vm_pid(self):
        client_sock, server_sock = socket.socketpair()
        try:
            client_sock.sendall(_frame({
                "schema_version": 2,
                "attempt_id": "attempt-1",
                "netns_name": "jarvis-attempt-1",
                "netns_inode": 888,
                "mount_namespace_inode": 777,
                "tap_name": "tapjarvis1",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-1",
                "jail_root": "/var/lib/jarvis/jail/attempt-1/root",
                "vm_pid": True,
                "vm_start_time_ticks": 987654,
                "nonce": "a" * 64,
            }))
            service = ObserverUnixService(
                socket_path="/tmp/not-used.sock",
                observer=_Observer(),
                signer=lambda payload: "signature",
                allowed_peer_uid=os.getuid(),
                socket_gid=os.getgid(),
                observer_id=_Observer.observer_id,
            )
            with self.assertRaisesRegex(Exception, "request schema"):
                service._handle(server_sock)
        finally:
            client_sock.close()
            server_sock.close()

    def test_boolean_schema_version_is_rejected(self):
        client_sock, server_sock = socket.socketpair()
        try:
            client_sock.sendall(_frame({
                "schema_version": True,
                "attempt_id": "attempt-1",
                "netns_name": "jarvis-attempt-1",
                "netns_inode": 888,
                "mount_namespace_inode": 777,
                "tap_name": "tapjarvis1",
                "cgroup_path": "/sys/fs/cgroup/jarvis.slice/attempt-1",
                "jail_root": "/var/lib/jarvis/jail/attempt-1/root",
                "vm_pid": 1234,
                "vm_start_time_ticks": 987654,
                "nonce": "a" * 64,
            }))
            service = ObserverUnixService(
                socket_path="/tmp/not-used.sock",
                observer=_Observer(),
                signer=lambda payload: "signature",
                allowed_peer_uid=os.getuid(),
                socket_gid=os.getgid(),
                observer_id=_Observer.observer_id,
            )
            with self.assertRaises(Exception):
                service._handle(server_sock)
        finally:
            client_sock.close()
            server_sock.close()


if __name__ == "__main__":
    unittest.main()
