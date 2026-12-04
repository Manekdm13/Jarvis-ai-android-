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


if __name__ == "__main__":
    unittest.main()
