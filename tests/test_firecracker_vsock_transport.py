import hashlib
import json
import struct
import unittest
from types import SimpleNamespace

from sandbox.firecracker_host.observer_client import ObserverUnixClient
from sandbox.firecracker_host.supervisor import TeardownEvidence
from sandbox.firecracker_host.vsock_transport import (
    VsockTransportError, _perform_proxy_handshake, _recv_exact, _recv_frame, _send_frame,
)


class _Reader:
    def __init__(self, value):
        self.value = bytearray(value)

    def recv(self, count):
        if not self.value:
            return b""
        take = min(count, 3)
        result = self.value[:take]
        del self.value[:take]
        return bytes(result)


class _Writer:
    def __init__(self):
        self.value = bytearray()

    def sendall(self, value):
        self.value.extend(value)


class VsockFrameTests(unittest.TestCase):

    def test_firecracker_proxy_handshake_uses_protocol_newlines(self):
        class Proxy:
            def __init__(self):
                self.sent = bytearray()
                self.response = bytearray(b"OK 1073741824\n")

            def sendall(self, payload):
                self.sent.extend(payload)

            def recv(self, count):
                if not self.response:
                    return b""
                value = self.response[:count]
                del self.response[:count]
                return bytes(value)

        proxy = Proxy()
        _perform_proxy_handshake(proxy, 4050)
        self.assertEqual(b"CONNECT 4050\n", bytes(proxy.sent))

    def test_firecracker_proxy_handshake_rejects_wrong_port(self):
        class Proxy:
            def sendall(self, payload):
                self.sent = payload

            def recv(self, count):
                return b"OK 4051\n"

        proxy = Proxy()
        with self.assertRaises(VsockTransportError):
            _perform_proxy_handshake(proxy, 4050)

    def test_frame_round_trip_with_fragmented_reads(self):
        writer = _Writer()
        payload = b'{"schema_version":1}'
        _send_frame(writer, payload)
        self.assertEqual(payload, _recv_frame(_Reader(writer.value)))

    def test_empty_and_oversized_frames_are_rejected(self):
        with self.assertRaises(VsockTransportError):
            _send_frame(_Writer(), b"")
        with self.assertRaises(VsockTransportError):
            _recv_frame(_Reader(struct.pack("!I", 64 * 1024 + 1)))

    def test_truncated_frame_is_rejected(self):
        with self.assertRaises(VsockTransportError):
            _recv_frame(_Reader(struct.pack("!I", 5) + b"xy"))


    def test_observer_client_verifies_pinned_signed_attestation(self):
        evidence = TeardownEvidence(True, True, True, True, True, True,
                                    "jarvis-host-observer-test0001", "attempt-1")
        unsigned = {
            "schema_version": 2,
            "observer_id": "jarvis-host-observer-test0001",
            "nonce": "a" * 64,
            "attempt_id": "attempt-1",
            "vm_pid": 1234,
            "netns_inode": 888,
            "mount_namespace_inode": 777,
            "vm_start_time_ticks": 987654,
            "evidence": {
                "vm_process_absent": True, "cgroup_empty": True,
                "process_tree_empty": True, "network_namespace_removed": True,
                "tap_device_removed": True, "writable_mounts_absent": True,
                "observed_attempt_id": "attempt-1",
            },
        }
        import json
        signed_bytes = json.dumps(unsigned, sort_keys=True, separators=(",", ":")).encode()
        client = ObserverUnixClient(
            socket_path="/run/jarvis-observer/observer.sock",
            expected_observer_id="jarvis-host-observer-test0001",
            expected_signing_key_id="observer-key-1",
            signature_verifier=lambda payload, signature, key_id:
                payload == signed_bytes and signature == "signature" and key_id == "observer-key-1",
        )
        attestation = {
            **unsigned,
            "signing_key_id": "observer-key-1",
            "signature": "signature",
        }
        self.assertTrue(client.verify(evidence, attestation))
        self.assertFalse(client.verify(
            evidence,
            {**attestation, "attempt_id": "attempt-2"},
        ))

    def test_guest_runner_adapter_binds_attempt_workspace_and_jail_socket(self):
        from sandbox.firecracker_host.vsock_transport import make_guest_runner
        calls = []
        fake_transport = SimpleNamespace(run=lambda **kwargs: calls.append(kwargs) or {"ok": True})
        runner = make_guest_runner(fake_transport, guest_port=4050, timeout_seconds=120)
        request = SimpleNamespace(
            attempt_id="attempt-1",
            workspace_digest="a" * 64,
            command_profile="unit-test",
        )
        vm = SimpleNamespace(jail_root="/var/lib/jarvis/jail/attempt-1/root")
        result = runner(request, vm)
        self.assertEqual({"ok": True}, result)
        self.assertEqual("/var/lib/jarvis/jail/attempt-1/root/vsock.sock", calls[0]["vsock_uds_path"])
        self.assertEqual("attempt-1", calls[0]["request"]["attempt_id"])
        self.assertEqual("a" * 64, calls[0]["request"]["workspace_digest"])
        self.assertEqual(120, calls[0]["request"]["timeout_seconds"])

    def test_guest_agent_uses_only_the_confined_runtime_profile_allowlist(self):
        from sandbox.firecracker_host.guest_runtime import PROFILES
        self.assertEqual(
            {"python-tests", "python-compile", "worker-specialists"},
            set(PROFILES),
        )
        self.assertNotIn("arbitrary-shell-command", PROFILES)
        for profile, argv in PROFILES.items():
            self.assertNotIn("/bin/sh", argv)
            self.assertNotIn("/bin/bash", argv)
            if profile.startswith("python-"):
                self.assertEqual("/usr/bin/python3", argv[0])
            elif profile == "worker-specialists":
                self.assertEqual(
                    ("/usr/bin/node", "--jitless", "--test",
                     "worker/test/specialist_execution.integration.test.mjs"),
                    argv,
                )
                self.assertNotIn("--experimental-strip-types", argv, profile,
                )

    def test_peer_certificate_fingerprint_is_sha256(self):
        from sandbox.firecracker_host.vsock_transport import _fingerprint
        cert = b"test-certificate"
        self.assertEqual(hashlib.sha256(cert).hexdigest(), _fingerprint(cert))


if __name__ == "__main__":
    unittest.main()
