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


class SelfImprovementRevisionHandoffTests(unittest.TestCase):
    def test_execute_next_task_pins_the_local_head_before_invoking_workspace(self):
        import json
        from types import SimpleNamespace

        revision = "a" * 40
        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            adapter = project / "scripts" / "jarvis_self_improvement_workspace.py"
            adapter.parent.mkdir()
            adapter.write_text("# test adapter\n", encoding="utf-8")
            completed = subprocess.CompletedProcess(
                args=[], returncode=0,
                stdout=json.dumps({"ok": True, "operation": "execute_next_task"}) + "\n",
            )
            with mock.patch.object(agent, "PROJECT", project), \
                 mock.patch.object(agent, "git", return_value=SimpleNamespace(returncode=0, stdout=revision)), \
                 mock.patch.object(agent.subprocess, "run", return_value=completed) as run:
                result = agent.run_task("self_improvement_workspace", {
                    "operation": "execute_next_task",
                    "mission": {"id": "mission-123", "approved_by_user": True},
                })

        self.assertTrue(result["ok"])
        request = json.loads(run.call_args.args[0][4])
        self.assertEqual(request["base_revision"], revision)
        self.assertEqual(request["operation"], "execute_next_task")

    def test_execute_next_task_fails_closed_when_local_head_cannot_be_resolved(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as directory:
            project = Path(directory)
            adapter = project / "scripts" / "jarvis_self_improvement_workspace.py"
            adapter.parent.mkdir()
            adapter.write_text("# test adapter\n", encoding="utf-8")
            with mock.patch.object(agent, "PROJECT", project), \
                 mock.patch.object(agent, "git", return_value=SimpleNamespace(returncode=1, stdout="git error")):
                result = agent.run_task("self_improvement_workspace", {
                    "operation": "execute_next_task",
                    "mission": {"id": "mission-123", "approved_by_user": True},
                })

        self.assertFalse(result["ok"])
        self.assertIn("Could not resolve", result["error"])
