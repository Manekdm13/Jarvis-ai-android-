import json
import unittest

from sandbox.firecracker_host.guest_init import GuestInitError, decode_request, encode_response


class GuestInitStrictTypeTests(unittest.TestCase):
    def request(self):
        return {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "workspace_digest": "a" * 64,
            "command_profile": "python-tests",
            "timeout_seconds": 30,
        }

    def decode(self, value):
        return decode_request(
            json.dumps(value).encode("utf-8"),
            expected_attempt_id="attempt-123",
            expected_workspace_digest="a" * 64,
        )

    def test_rejects_boolean_schema_version(self):
        value = self.request()
        value["schema_version"] = True
        with self.assertRaises(GuestInitError):
            self.decode(value)

    def test_rejects_non_string_attempt_identity(self):
        for identity in (None, 123, True, ["attempt-123"], {}):
            value = self.request()
            value["attempt_id"] = identity
            with self.subTest(identity=identity), self.assertRaises(GuestInitError):
                self.decode(value)

    def test_rejects_invalid_expected_identity_without_type_error(self):
        for identity in (None, 123, True, "../attempt"):
            with self.subTest(identity=identity), self.assertRaises(GuestInitError):
                decode_request(
                    json.dumps(self.request()).encode("utf-8"),
                    expected_attempt_id=identity,
                    expected_workspace_digest="a" * 64,
                )

    def test_rejects_non_string_response_identity(self):
        for identity in (None, 123, True, []):
            with self.subTest(identity=identity), self.assertRaises(GuestInitError):
                encode_response(attempt_id=identity, exit_code=0, output=b"ok")

    def test_response_still_emits_digest_bound_output(self):
        result = json.loads(encode_response(
            attempt_id="attempt-123", exit_code=0, output=b"ok"
        ))
        self.assertEqual(result["attempt_id"], "attempt-123")
        self.assertEqual(result["output_bytes"], 2)
        self.assertEqual(result["output_sha256"], "2689367b205c16ce32ed4200942b8b8b1e262dfc70d9bc9fbc77c4968b6c0e5d")


if __name__ == "__main__":
    unittest.main()
