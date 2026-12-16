import json
import socket
import struct
import unittest
from types import SimpleNamespace

from sandbox.firecracker_host.supervisor import AttemptRequest
from sandbox.firecracker_host.vsock_transport import (
    VsockGuestTransport,
    VsockTransportError,
)


class FakeSocket:
    def __init__(self, response):
        self.response = bytearray(response)
        self.sent = []
        self.timeout = None
        self.closed = False

    def settimeout(self, value):
        self.timeout = value

    def connect(self, path):
        self.path = path

    def sendall(self, data):
        self.sent.append(data)

    def recv(self, size):
        if not self.response:
            return b""
        result = bytes(self.response[:size])
        del self.response[:size]
        return result

    def close(self):
        self.closed = True


class VsockGuestTransportTests(unittest.TestCase):
    def make_request(self):
        return AttemptRequest(
            attempt_id="attempt-1",
            task_id="task-1",
            approval_scope_digest="a" * 64,
            fencing_token="fence-1",
            workspace_digest="b" * 64,
            manifest={},
            payloads={},
            command_profile="python-tests",
            limits={
                "cpu_millis": 1000,
                "memory_bytes": 256 * 1024 * 1024,
                "pids": 32,
                "io_read_bps": 1024 * 1024,
                "io_write_bps": 1024 * 1024,
            },
        )

    def make_response(self):
        body = json.dumps({
            "schema_version": 1,
            "attempt_id": "attempt-1",
            "exit_code": 0,
            "output_bytes": 2,
            "output_sha256": "2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c4968b6c0e5d",
            "output_b64": "b2s=",
        }, separators=(",", ":")).encode()
        return b"OK 1073741824\n" + struct.pack("!I", len(body)) + body

    def test_uses_unix_socket_handshake_and_bounded_framing(self):
        fake = FakeSocket(self.make_response())
        transport = VsockGuestTransport(socket_factory=lambda family, kind: fake)
        result = transport(self.make_request(), SimpleNamespace(
            jail_root="/srv/jailer/firecracker/attempt-1/root"
        ))
        self.assertEqual(result["attempt_id"], "attempt-1")
        self.assertEqual(fake.path, "/srv/jailer/firecracker/attempt-1/root/vsock.sock")
        self.assertEqual(fake.sent[0], b"CONNECT 1052\n")
        self.assertTrue(fake.closed)

    def test_rejects_bad_proxy_handshake(self):
        fake = FakeSocket(b"ERR 1052\n")
        transport = VsockGuestTransport(socket_factory=lambda family, kind: fake)
        with self.assertRaises(VsockTransportError):
            transport(self.make_request(), SimpleNamespace(jail_root="/tmp/jail"))
        self.assertTrue(fake.closed)

    def test_rejects_invalid_workspace_digest_before_connect(self):
        fake = FakeSocket(self.make_response())
        request = self.make_request()
        request = AttemptRequest(**{**request.__dict__, "workspace_digest": "bad"})
        transport = VsockGuestTransport(socket_factory=lambda family, kind: fake)
        with self.assertRaises(VsockTransportError):
            transport(request, SimpleNamespace(jail_root="/tmp/jail"))
        self.assertEqual(fake.sent, [])

    def test_rejects_guest_port_echo_instead_of_host_assigned_port(self):
        fake = FakeSocket(b"OK 1052\n")
        transport = VsockGuestTransport(socket_factory=lambda family, kind: fake)
        with self.assertRaises(VsockTransportError):
            transport(self.make_request(), SimpleNamespace(jail_root="/tmp/jail"))
        self.assertTrue(fake.closed)


if __name__ == "__main__":
    unittest.main()
