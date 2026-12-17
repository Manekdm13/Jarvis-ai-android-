import json
import socket
import struct
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from firecracker_kvm_vsock_smoke import _exchange_guest_request


class _FakeVsockProxy:
    def __init__(self, response):
        self.response = bytearray(b"OK 1073741824\\n" + response)
        self.sent = bytearray()
        self.address = None
        self.timeout = None

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return None

    def settimeout(self, value):
        self.timeout = value

    def connect(self, address):
        self.address = address

    def sendall(self, payload):
        self.sent.extend(payload)

    def recv(self, count):
        part = self.response[:count]
        del self.response[:count]
        return bytes(part)


class FirecrackerKvmSmokeTransportTests(unittest.TestCase):
    def test_smoke_client_uses_guest_init_port_and_bounded_framing(self):
        response = {"schema_version": 1, "attempt_id": "ci-fc-smoke"}
        encoded = json.dumps(response, separators=(",", ":")).encode()
        framed = struct.pack("!I", len(encoded)) + encoded
        fake = _FakeVsockProxy(framed)
        request = {
            "schema_version": 1,
            "attempt_id": "ci-fc-smoke",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 30,
        }
        result = _exchange_guest_request(request, vsock_uds_path="/tmp/vsock.sock", socket_factory=lambda *_args: fake)
        self.assertEqual(response, result)
        self.assertEqual("/tmp/vsock.sock", fake.address)
        self.assertEqual(20, fake.timeout)
        self.assertTrue(fake.sent.startswith(b"CONNECT 1052\\n"))
        framed_request = fake.sent[len(b"CONNECT 1052\\n"):]
        size = struct.unpack("!I", framed_request[:4])[0]
        self.assertEqual(size, len(framed_request) - 4)
        self.assertEqual(request, json.loads(framed_request[4:].decode()))

    def test_smoke_client_rejects_empty_response(self):
        fake = _FakeVsockProxy(b"")
        request = {
            "schema_version": 1,
            "attempt_id": "ci-fc-smoke",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 30,
        }
        with self.assertRaises(RuntimeError):
            _exchange_guest_request(request, vsock_uds_path="/tmp/vsock.sock", socket_factory=lambda *_args: fake)


if __name__ == "__main__":
    unittest.main()
