import io
import subprocess
import tempfile
from pathlib import Path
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



class DeviceTaskLeaseRenewalTests(unittest.TestCase):
    @mock.patch.object(agent, "http_json", return_value={"ok": True})
    def test_renew_device_task_claim_uses_device_scoped_claim_token(self, http_json):
        config = {
            "device_id": "termux-test",
            "device_token": "device-token-" + "x" * 40,
            "gateway": "https://gateway.test",
        }
        result = agent.renew_device_task_claim(
            config, "task-123", "claim-token-" + "y" * 32
        )
        self.assertTrue(result["ok"])
        http_json.assert_called_once_with(
            "https://gateway.test/v1/device/tasks/renew",
            agent.device_auth_token(config),
            "POST",
            {
                "device_id": "termux-test",
                "task_id": "task-123",
                "claim_token": "claim-token-" + "y" * 32,
            },
            timeout=3,
            max_attempts=1,
        )

    def test_background_lease_heartbeat_retries_until_stopped(self):
        with mock.patch.object(agent, "renew_device_task_claim", return_value={"ok": True}) as renew:
            stop, thread = agent._start_task_lease_heartbeat(
                {"device_id": "termux-test"}, "task-123", "claim-token-" + "y" * 32,
                interval=0.01,
            )
            try:
                deadline = agent.time.monotonic() + 2
                while renew.call_count == 0 and agent.time.monotonic() < deadline:
                    agent.time.sleep(0.005)
                self.assertGreaterEqual(renew.call_count, 1)
            finally:
                stop.set()
                thread.join(timeout=2)
            self.assertFalse(thread.is_alive())


    @mock.patch.object(agent, "http_json", return_value={"ok": True})
    @mock.patch.object(agent, "run_task", return_value={"ok": True, "summary": "done"})
    @mock.patch.object(agent, "report")
    def test_task_stops_and_joins_lease_heartbeat_before_result_ack(self, report, run_task, http_json):
        stop = agent.threading.Event()
        heartbeat = mock.Mock()
        with mock.patch.object(agent, "_start_task_lease_heartbeat", return_value=(stop, heartbeat)):
            agent.process_device_task(
                {"device_id": "termux-test", "device_token": "device-token-" + "x" * 40,
                 "gateway": "https://gateway.test"},
                {"id": "task-123", "action": "git_status",
                 "claim_token": "claim-token-" + "y" * 32},
            )

        self.assertTrue(stop.is_set())
        heartbeat.join.assert_called_once_with(timeout=5)
        run_task.assert_called_once_with("git_status", None)
        result_call = http_json.call_args
        self.assertEqual(result_call.args[0], "https://gateway.test/v1/device/tasks/result")
        self.assertEqual(result_call.args[3]["status"], "completed")

    @mock.patch.object(agent, "http_json", return_value={"ok": True})
    @mock.patch.object(agent, "run_task", side_effect=RuntimeError("simulated task failure"))
    @mock.patch.object(agent, "report")
    def test_task_failure_still_stops_heartbeat_before_failed_result_ack(self, report, run_task, http_json):
        stop = agent.threading.Event()
        heartbeat = mock.Mock()
        with mock.patch.object(agent, "_start_task_lease_heartbeat", return_value=(stop, heartbeat)):
            agent.process_device_task(
                {"device_id": "termux-test", "device_token": "device-token-" + "x" * 40,
                 "gateway": "https://gateway.test"},
                {"id": "task-456", "action": "worker_tests",
                 "claim_token": "claim-token-" + "z" * 32},
            )

        self.assertTrue(stop.is_set())
        heartbeat.join.assert_called_once_with(timeout=5)
        self.assertEqual(http_json.call_args.args[3]["status"], "failed")
        self.assertIn("simulated task failure", http_json.call_args.args[3]["result"]["error"])


    def test_background_lease_heartbeat_recovers_after_network_timeout(self):
        renewed = agent.threading.Event()
        calls = []

        def renew(*_args):
            calls.append("attempt")
            if len(calls) == 1:
                raise TimeoutError("simulated mobile-network timeout")
            renewed.set()
            return {"ok": True}

        with mock.patch.object(agent, "renew_device_task_claim", side_effect=renew):
            stop, thread = agent._start_task_lease_heartbeat(
                {"device_id": "termux-test"}, "task-timeout",
                "claim-token-" + "t" * 32, interval=0.01,
            )
            try:
                self.assertTrue(renewed.wait(timeout=2))
            finally:
                stop.set()
                thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.assertEqual(len(calls), 2)

    def test_stopping_heartbeat_during_inflight_renewal_prevents_another_attempt(self):
        entered = agent.threading.Event()
        release = agent.threading.Event()
        calls = []

        def renew(*_args):
            calls.append("attempt")
            entered.set()
            self.assertTrue(release.wait(timeout=2))
            return {"ok": True}

        with mock.patch.object(agent, "renew_device_task_claim", side_effect=renew):
            stop, thread = agent._start_task_lease_heartbeat(
                {"device_id": "termux-test"}, "task-race",
                "claim-token-" + "r" * 32, interval=0.01,
            )
            self.assertTrue(entered.wait(timeout=2))
            stop.set()
            release.set()
            thread.join(timeout=2)

        self.assertFalse(thread.is_alive())
        self.assertEqual(calls, ["attempt"])

    @mock.patch.object(agent, "report")
    def test_result_ack_waits_until_heartbeat_join_finishes(self, _report):
        order = []
        stop = agent.threading.Event()
        heartbeat = mock.Mock()
        heartbeat.join.side_effect = lambda timeout: order.append("heartbeat_joined")

        def run_task(*_args):
            order.append("task_finished")
            return {"ok": True, "summary": "done"}

        def http_json(url, *_args):
            if url.endswith("/v1/device/tasks/result"):
                order.append("result_ack")
            return {"ok": True}

        with mock.patch.object(agent, "_start_task_lease_heartbeat", return_value=(stop, heartbeat)), \
             mock.patch.object(agent, "run_task", side_effect=run_task), \
             mock.patch.object(agent, "http_json", side_effect=http_json):
            agent.process_device_task(
                {"device_id": "termux-test", "device_token": "device-token-" + "x" * 40,
                 "gateway": "https://gateway.test"},
                {"id": "task-order", "action": "git_status",
                 "claim_token": "claim-token-" + "o" * 32},
            )

        self.assertEqual(order, ["task_finished", "heartbeat_joined", "result_ack"])
        self.assertTrue(stop.is_set())



class RepositoryInspectionTests(unittest.TestCase):
    def test_repo_inspect_returns_read_only_git_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            subprocess.run(["git", "init", "-q"], cwd=project, check=True)
            subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=project, check=True)
            subprocess.run(["git", "config", "user.name", "JARVIS Test"], cwd=project, check=True)
            tracked = project / "README.md"
            tracked.write_text("repository inspection fixture\\n")
            subprocess.run(["git", "add", "README.md"], cwd=project, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=project, check=True)

            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_inspect")

            self.assertTrue(result["ok"])
            self.assertTrue(result["read_only"])
            self.assertEqual(result["tracked_file_count"], 1)
            self.assertEqual(result["tracked_path_sample"], ["README.md"])
            self.assertTrue(result["working_tree_clean"])
            self.assertEqual(tracked.read_text(), "repository inspection fixture\\n")
            self.assertEqual(
                subprocess.run(["git", "status", "--porcelain"], cwd=project,
                               text=True, capture_output=True, check=True).stdout,
                "",
            )

    def test_repo_inspect_rejects_missing_repository(self):
        with mock.patch.object(agent, "PROJECT", Path("/path/that/does/not/exist")):
            result = agent.run_task("repo_inspect")
        self.assertFalse(result["ok"])
        self.assertIn("not found", result["error"].lower())




class RepositorySourceReadTests(unittest.TestCase):
    def make_repository(self, project):
        subprocess.run(["git", "init", "-q"], cwd=project, check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=project, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS Test"], cwd=project, check=True)
        source = project / "app" / "src" / "Main.kt"
        source.parent.mkdir(parents=True)
        source.write_text("package example\\nfun main() = Unit\\n", encoding="utf-8")
        secret = project / ".env"
        secret.write_text("API_KEY=should-never-be-read\\n", encoding="utf-8")
        subprocess.run(["git", "add", "app/src/Main.kt", ".env"], cwd=project, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=project, check=True)
        return source, secret

    def test_reads_only_tracked_source_and_returns_revision_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            source, _ = self.make_repository(project)
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_read_file", {"path": "app/src/Main.kt"})
            self.assertTrue(result["ok"])
            self.assertTrue(result["read_only"])
            self.assertEqual(result["path"], "app/src/Main.kt")
            self.assertEqual(result["content"], source.read_text(encoding="utf-8"))
            self.assertRegex(result["revision"], r"^[0-9a-f]{40}$")

    def test_secret_files_are_never_read_even_when_tracked(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self.make_repository(project)
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_read_file", {"path": ".env"})
            self.assertFalse(result["ok"])
            self.assertIn("excluded", result["error"].lower())

    def test_path_traversal_and_untracked_files_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self.make_repository(project)
            (project / "untracked.txt").write_text("private local data", encoding="utf-8")
            with mock.patch.object(agent, "PROJECT", project):
                traversal = agent.run_task("repo_read_file", {"path": "../outside.txt"})
                untracked = agent.run_task("repo_read_file", {"path": "untracked.txt"})
            self.assertFalse(traversal["ok"])
            self.assertFalse(untracked["ok"])
            self.assertIn("tracked", untracked["error"].lower())

    def test_symlink_cannot_escape_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory) / "repo"
            project.mkdir()
            outside = Path(directory) / "outside.txt"
            outside.write_text("outside secret", encoding="utf-8")
            self.make_repository(project)
            (project / "escape.txt").symlink_to(outside)
            subprocess.run(["git", "add", "escape.txt"], cwd=project, check=True)
            subprocess.run(["git", "commit", "-qm", "add symlink"], cwd=project, check=True)
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_read_file", {"path": "escape.txt"})
            self.assertFalse(result["ok"])
            self.assertIn("escapes", result["error"].lower())

    def test_symlink_cannot_alias_a_credential_file_inside_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self.make_repository(project)
            (project / "credential-alias.txt").symlink_to(project / ".env")
            subprocess.run(["git", "add", "credential-alias.txt"], cwd=project, check=True)
            subprocess.run(["git", "commit", "-qm", "add credential alias"], cwd=project, check=True)
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_read_file", {"path": "credential-alias.txt"})
            self.assertFalse(result["ok"])
            self.assertIn("credential", result["error"].lower())

    def test_oversized_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            self.make_repository(project)
            large = project / "large.txt"
            large.write_text("x" * 32_769, encoding="utf-8")
            subprocess.run(["git", "add", "large.txt"], cwd=project, check=True)
            subprocess.run(["git", "commit", "-qm", "large fixture"], cwd=project, check=True)
            with mock.patch.object(agent, "PROJECT", project):
                result = agent.run_task("repo_read_file", {"path": "large.txt"})
            self.assertFalse(result["ok"])
            self.assertIn("32 KiB", result["error"])

if __name__ == "__main__":
    unittest.main()
