import hashlib
import json
import struct
import unittest

from sandbox.firecracker_host.vsock_transport import (
    VsockTransportError, _recv_exact, _recv_frame, _send_frame,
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

    def test_peer_certificate_fingerprint_is_sha256(self):
        from sandbox.firecracker_host.vsock_transport import _fingerprint
        cert = b"test-certificate"
        self.assertEqual(hashlib.sha256(cert).hexdigest(), _fingerprint(cert))


if __name__ == "__main__":
    unittest.main()
