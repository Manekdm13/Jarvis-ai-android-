import base64
import hashlib
import ssl
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from firecracker_kvm_vsock_smoke import (
    SMOKE_PROFILES, _exchange_guest_request, _run_guest_profiles, _validate_response,
)


class _FakeTransport:
    calls = []

    def __init__(self, **kwargs):
        self.config = kwargs

    def run(self, **kwargs):
        self.calls.append((self.config, kwargs))
        return {"schema_version": 1, "attempt_id": "ci-fc-smoke"}


class FirecrackerKvmSmokeTransportTests(unittest.TestCase):
    def setUp(self):
        _FakeTransport.calls = []

    def test_smoke_client_uses_mtls_guest_agent_port_and_identity_pin(self):
        context = ssl.create_default_context()
        request = {
            "schema_version": 1,
            "attempt_id": "ci-fc-smoke",
            "workspace_digest": "a" * 64,
            "command_profile": "worker-specialists",
            "timeout_seconds": 30,
        }
        result = _exchange_guest_request(
            request,
            vsock_uds_path="/tmp/vsock.sock",
            tls_context=context,
            guest_cert_sha256="b" * 64,
            transport_factory=_FakeTransport,
        )
        self.assertEqual({"schema_version": 1, "attempt_id": "ci-fc-smoke"}, result)
        config, call = _FakeTransport.calls[0]
        self.assertIs(context, config["tls_context"])
        self.assertEqual("b" * 64, config["expected_guest_cert_sha256"])
        self.assertEqual("jarvis-firecracker-guest", config["guest_server_name"])
        self.assertEqual(20, config["timeout_seconds"])
        self.assertEqual("/tmp/vsock.sock", call["vsock_uds_path"])
        self.assertEqual(4050, call["guest_port"])
        self.assertEqual(request, call["request"])


    def test_kvm_smoke_executes_every_fixed_guest_profile_over_mtls(self):
        calls = []
        context = ssl.create_default_context()

        def exchange(request, **kwargs):
            calls.append((request, kwargs))
            output = request["command_profile"].encode("ascii")
            return {
                "schema_version": 1,
                "attempt_id": "ci-fc-smoke",
                "exit_code": 0,
                "output_bytes": len(output),
                "output_sha256": hashlib.sha256(output).hexdigest(),
                "output_b64": base64.b64encode(output).decode("ascii"),
            }

        outputs = _run_guest_profiles(
            attempt_id="ci-fc-smoke",
            workspace_digest="a" * 64,
            vsock_uds_path="/tmp/vsock.sock",
            tls_context=context,
            guest_cert_sha256="b" * 64,
            exchange=exchange,
        )
        self.assertEqual(SMOKE_PROFILES, tuple(request["command_profile"] for request, _ in calls))
        self.assertEqual(set(SMOKE_PROFILES), set(outputs))
        self.assertTrue(all(kwargs["tls_context"] is context for _, kwargs in calls))
        self.assertTrue(all(kwargs["guest_cert_sha256"] == "b" * 64 for _, kwargs in calls))

    def test_kvm_smoke_stops_when_any_guest_profile_fails(self):
        calls = []

        def exchange(request, **kwargs):
            calls.append(request["command_profile"])
            output = b"python profile failed"
            return {
                "schema_version": 1,
                "attempt_id": "ci-fc-smoke",
                "exit_code": 9,
                "output_bytes": len(output),
                "output_sha256": hashlib.sha256(output).hexdigest(),
                "output_b64": base64.b64encode(output).decode("ascii"),
            }

        with self.assertRaisesRegex(RuntimeError, "Guest test profile failed: 9"):
            _run_guest_profiles(
                attempt_id="ci-fc-smoke",
                workspace_digest="a" * 64,
                vsock_uds_path="/tmp/vsock.sock",
                tls_context=ssl.create_default_context(),
                guest_cert_sha256="b" * 64,
                exchange=exchange,
            )
        self.assertEqual(["python-tests"], calls)

    def test_nonzero_guest_profile_reports_verified_bounded_output(self):
        output = b"AssertionError: specialist mission did not complete"
        response = {
            "schema_version": 1,
            "attempt_id": "ci-fc-smoke",
            "exit_code": 9,
            "output_bytes": len(output),
            "output_sha256": hashlib.sha256(output).hexdigest(),
            "output_b64": base64.b64encode(output).decode("ascii"),
        }
        with self.assertRaisesRegex(RuntimeError, "Guest test profile failed: 9") as raised:
            _validate_response(response)
        self.assertIn("AssertionError: specialist mission did not complete", str(raised.exception))

    def test_smoke_client_rejects_non_absolute_proxy_path(self):
        with self.assertRaises(RuntimeError):
            _exchange_guest_request(
                {"attempt_id": "ci-fc-smoke"},
                vsock_uds_path="vsock.sock",
                tls_context=ssl.create_default_context(),
                guest_cert_sha256="b" * 64,
                transport_factory=_FakeTransport,
            )
        self.assertEqual([], _FakeTransport.calls)


if __name__ == "__main__":
    unittest.main()
