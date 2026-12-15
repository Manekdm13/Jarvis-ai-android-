import base64
import hashlib
import unittest

from sandbox.firecracker_host.host_backend import HostBackendError, validate_guest_response


class GuestResponseValidationTests(unittest.TestCase):
    def response(self, payload=b"guest result"):
        return {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "exit_code": 0,
            "output_bytes": len(payload),
            "output_sha256": hashlib.sha256(payload).hexdigest(),
            "output_b64": base64.b64encode(payload).decode("ascii"),
        }

    def test_accepts_digest_bound_response(self):
        result = validate_guest_response(self.response(), "attempt-123")
        self.assertEqual(result["attempt_id"], "attempt-123")

    def test_rejects_wrong_attempt_and_digest(self):
        result = self.response()
        result["attempt_id"] = "attempt-other"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_sha256"] = "0" * 64
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_noncanonical_schema_and_boolean_numbers(self):
        result = self.response()
        result["extra"] = "unexpected"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["exit_code"] = True
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_bytes"] = True
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_output_above_guest_frame_budget(self):
        result = self.response(b"x" * (64 * 1024 + 1))
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_invalid_base64_and_oversized_output(self):
        result = self.response()
        result["output_b64"] = "%%%not-base64%%%"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_bytes"] = 64 * 1024 * 1024 + 1
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")


if __name__ == "__main__":
    unittest.main()
