import json
import unittest

from sandbox.firecracker_host.guest_init import GuestInitError, decode_request, encode_response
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

    def test_response_contains_bounded_output_digest(self):
        raw = encode_response(attempt_id="attempt-1", exit_code=0, output=b"ok")
        result = json.loads(raw)
        self.assertEqual(result["output_bytes"], 2)
        self.assertEqual(result["output_sha256"], "2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c4968b6c0e5d")


if __name__ == "__main__":
    unittest.main()
