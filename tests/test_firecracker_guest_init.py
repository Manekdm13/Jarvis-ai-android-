import json
import socket
import struct
import threading
import unittest

from sandbox.firecracker_host.guest_init import (
    GuestInitError, decode_request, encode_response, serve_vsock_connection,
)
from sandbox.firecracker_host.watchdog import VMWatchdog


class GuestInitContractTests(unittest.TestCase):
    def test_request_is_bound_to_attempt_and_workspace(self):
        request = {
            "schema_version": 1,
            "attempt_id": "attempt-1",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 30,
        }
        result = decode_request(
            json.dumps(request).encode(),
            expected_attempt_id="attempt-1",
            expected_workspace_digest="a" * 64,
        )
        self.assertEqual(result["command_profile"], "python-tests")

    def test_rejects_workspace_mismatch(self):
        request = {
            "schema_version": 1,
            "attempt_id": "attempt-1",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 30,
        }
        with self.assertRaises(GuestInitError):
            decode_request(
                json.dumps(request).encode(),
                expected_attempt_id="attempt-1",
                expected_workspace_digest="b" * 64,
            )


    def test_guest_vsock_service_uses_bounded_request_and_executor(self):
        guest, host = socket.socketpair()
        request = {
            "schema_version": 1,
            "attempt_id": "attempt-1",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 10,
        }
        raw = json.dumps(request, separators=(",", ":")).encode()
        host.sendall(struct.pack("!I", len(raw)) + raw)
        worker = threading.Thread(
            target=serve_vsock_connection,
            kwargs={
                "conn": guest,
                "expected_attempt_id": "attempt-1",
                "expected_workspace_digest": "a" * 64,
                "executor": lambda profile, timeout: (0, b"guest-ok"),
            },
        )
        worker.start()
        host.settimeout(2)
        header = bytearray()
        while len(header) < 4:
            header.extend(host.recv(4 - len(header)))
        size = struct.unpack("!I", header)[0]
        response = bytearray()
        while len(response) < size:
            response.extend(host.recv(size - len(response)))
        worker.join(timeout=2)
        guest.close()
        host.close()
        result = json.loads(response.decode())
        self.assertEqual(result["attempt_id"], "attempt-1")
        self.assertEqual(result["output_bytes"], len(b"guest-ok"))
        self.assertEqual(result["exit_code"], 0)

    def test_response_contains_bounded_output_digest(self):
        raw = encode_response(attempt_id="attempt-1", exit_code=0, output=b"ok")
        result = json.loads(raw)
        self.assertEqual(result["output_bytes"], 2)
        self.assertEqual(result["output_sha256"], "2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c4968b6c0e5d")


if __name__ == "__main__":
    unittest.main()
