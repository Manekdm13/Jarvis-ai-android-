import io
import socket
import ssl
import unittest
import urllib.error
from unittest import mock

from scripts import jarvis_termux_agent as agent


class RetryClassificationTests(unittest.TestCase):
    def test_transient_tls_eof_is_retryable(self):
        error = ssl.SSLEOFError("UNEXPECTED_EOF_WHILE_READING")
        self.assertTrue(agent._is_retryable_network_error(error))
        self.assertTrue(agent._is_retryable_network_error(urllib.error.URLError(error)))

    def test_certificate_validation_error_is_not_retryable(self):
        error = ssl.SSLCertVerificationError("certificate verify failed")
        self.assertFalse(agent._is_retryable_network_error(error))

    def test_mobile_dns_resolution_failure_is_retryable(self):
        error = socket.gaierror(-2, "Name or service not known")
        self.assertTrue(agent._is_retryable_network_error(error))
        self.assertTrue(agent._is_retryable_network_error(urllib.error.URLError(error)))

    def test_retryable_http_statuses(self):
        for status in (408, 425, 429, 500, 502, 503, 504):
            error = urllib.error.HTTPError("https://example.test", status, "retry", {}, None)
            self.assertTrue(agent._is_retryable_network_error(error), status)

    def test_auth_and_legacy_route_errors_are_not_retryable(self):
        for status in (401, 403, 404):
            error = urllib.error.HTTPError("https://example.test", status, "permanent", {}, None)
            self.assertFalse(agent._is_retryable_network_error(error), status)

    @mock.patch.object(agent.time, "sleep")
    @mock.patch.object(agent.urllib.request, "urlopen")
    def test_http_json_retries_tls_eof_then_succeeds(self, urlopen, _sleep):
        response = mock.MagicMock()
        response.__enter__.return_value = response
        response.read.return_value = b'{"ok": true}'
        urlopen.side_effect = [
            urllib.error.URLError(ssl.SSLEOFError("UNEXPECTED_EOF_WHILE_READING")),
            response,
        ]
        self.assertEqual(agent.http_json("https://example.test"), {"ok": True})
        self.assertEqual(urlopen.call_count, 2)
        self.assertEqual(_sleep.call_count, 1)

    @mock.patch.object(agent.time, "sleep")
    @mock.patch.object(agent.urllib.request, "urlopen")
    def test_http_json_does_not_retry_auth_failure(self, urlopen, sleep):
        error = urllib.error.HTTPError("https://example.test", 401, "unauthorized", {}, None)
        urlopen.side_effect = error
        with self.assertRaises(urllib.error.HTTPError):
            agent.http_json("https://example.test")
        self.assertEqual(urlopen.call_count, 1)
        sleep.assert_not_called()


class HttpErrorDiagnosticsTests(unittest.TestCase):
    def test_http_error_reports_endpoint_rate_limit_and_body(self):
        headers = {
            "X-RateLimit-Remaining": "0",
            "X-RateLimit-Reset": "1796400000",
            "CF-Ray": "test-ray-id",
        }
        error = urllib.error.HTTPError(
            "https://api.github.com/repos/example/repo/issues",
            403,
            "Forbidden",
            headers,
            io.BytesIO(b'{"message":"API rate limit exceeded"}'),
        )
        diagnostic = agent.describe_http_error(error)
        self.assertIn("api.github.com/repos/example/repo/issues", diagnostic)
        self.assertIn("API rate limit exceeded", diagnostic)
        self.assertIn("rate-limit-remaining=0", diagnostic)
        self.assertIn("cf-ray=test-ray-id", diagnostic)

    def test_http_error_diagnostic_redacts_bearer_tokens(self):
        error = urllib.error.HTTPError(
            "https://gateway.example.test/v1/device/heartbeat",
            403,
            "Forbidden",
            {},
            io.BytesIO(b'{"error":"Bearer abcdefghijklmnopqrstuvwxyz0123456789 denied"}'),
        )
        diagnostic = agent.describe_http_error(error)
        self.assertIn("gateway.example.test/v1/device/heartbeat", diagnostic)
        self.assertNotIn("abcdefghijklmnopqrstuvwxyz0123456789", diagnostic)
        self.assertIn("[REDACTED]", diagnostic)


class DeviceQueueIdleTests(unittest.TestCase):
    @mock.patch.object(agent, "get_tasks")
    @mock.patch.object(agent, "get_device_task", return_value={"ok": True, "task": None})
    def test_empty_d1_queue_does_not_fall_back_to_github_issues(self, _get_device_task, get_tasks):
        agent.process_pending({"device_id": "termux-test", "gateway": "https://gateway.test"})
        get_tasks.assert_not_called()


class WorkerTaskInstallTests(unittest.TestCase):
    @mock.patch.object(agent.subprocess, "run")
    def test_worker_tests_install_without_creating_package_lock(self, run):
        from pathlib import Path
        from tempfile import TemporaryDirectory

        run.return_value = mock.Mock(returncode=0, stdout="ok")
        with TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "worker").mkdir()
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("worker_tests")

        self.assertTrue(result["ok"])
        self.assertEqual(run.call_count, 3)
        install_command = run.call_args_list[0].args[0]
        self.assertEqual(
            install_command,
            ["npm", "install", "--no-package-lock", "--no-audit", "--no-fund"],
        )
        self.assertEqual(run.call_args_list[1].args[0], ["npm", "test"])
        self.assertEqual(run.call_args_list[2].args[0], ["npm", "run", "typecheck"])


if __name__ == "__main__":
    unittest.main()
