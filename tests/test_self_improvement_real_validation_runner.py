"""Exercise real validation subprocess orchestration using controlled stub executables.

The fixture verifies command dispatch and failure propagation, not real Worker or
Android test execution; those remain covered by the repository CI jobs.
"""
import importlib.util
import os
import shlex
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_validation_runner_acceptance", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class RealValidationRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        root = Path(self.temp.name)
        self.workspaces = root / "workspaces"
        self.target = self.workspaces / "validation-runner"
        self.target.mkdir(parents=True)
        self.bin = root / "bin"
        self.bin.mkdir()
        self.log = root / "commands.log"
        self.sdk = root / "android-sdk"
        self.sdk.mkdir()
        subprocess.run(["git", "init", "-q", str(self.target)], check=True)
        subprocess.run(["git", "config", "user.email", "runner-test@example.invalid"], cwd=self.target, check=True)
        subprocess.run(["git", "config", "user.name", "Validation runner test"], cwd=self.target, check=True)
        (self.target / "fixture.txt").write_text("validation fixture\n", encoding="utf-8")
        subprocess.run(["git", "add", "."], cwd=self.target, check=True)
        subprocess.run(["git", "commit", "-qm", "validation fixture"], cwd=self.target, check=True)

        self._patches = [
            patch.object(workspace, "WORKSPACES", self.workspaces),
            patch.dict(os.environ, {
                "PATH": str(self.bin) + os.pathsep + os.environ.get("PATH", ""),
                "VALIDATION_LOG": str(self.log),
                "ANDROID_HOME": str(self.sdk),
            }),
        ]
        for item in self._patches:
            item.start()
        self.mission = {"id": "validation-runner", "max_build_minutes": 1}

    def tearDown(self):
        for item in reversed(self._patches):
            item.stop()
        self.temp.cleanup()

    def _command(self, name, exit_code=0):
        path = self.bin / name
        path.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$*" >> {shlex.quote(str(self.log))}\n'
            f'echo "executed {name}"\nexit {exit_code}\n',
            encoding="utf-8",
        )
        path.chmod(0o755)

    def test_validation_profiles_follow_changed_engine_paths(self):
        self.assertEqual(
            ["python_tests"],
            workspace.validation_checks_for_paths([
                "scripts/jarvis_three_engine_orchestrator.py",
                "tests/test_three_engine_orchestrator.py",
            ]),
        )
        self.assertEqual(
            ["python_tests", "worker_tests"],
            workspace.validation_checks_for_paths([
                "worker/src/specialist.ts",
                "worker/test/specialist_execution.integration.test.mjs",
            ]),
        )
        self.assertEqual(
            ["worker_specialist_tests"],
            workspace.validation_checks_for_paths([
                "worker/src/tool_registry.ts",
                "worker/src/tool_router.ts",
                "worker/src/core_tools.ts",
                "worker/src/food_science_tools.ts",
                "worker/src/food-science.ts",
                "worker/test/specialist_execution.integration.test.mjs",
            ]),
        )
        self.assertEqual(
            ["python_tests", "android_unit", "android_build"],
            workspace.validation_checks_for_paths(["app/src/main/java/Jarvis.kt"]),
        )
        self.assertEqual(
            ["python_tests", "worker_tests", "android_unit", "android_build"],
            workspace.validation_checks_for_paths(["worker/src/specialist.ts", "app/build.gradle.kts"]),
        )

    def test_model_patch_blank_separator_between_file_blocks_is_normalized(self):
        source = self.target / "worker" / "src" / "answer.py"
        source.parent.mkdir(parents=True)
        source.write_text("answer = 1\n", encoding="utf-8")
        test_file = self.target / "tests" / "test_answer.py"
        test_file.parent.mkdir()
        test_file.write_text("assert 'answer = 1' in open('worker/src/answer.py').read()\n", encoding="utf-8")
        patch_text = (
            "diff --git a/worker/src/answer.py b/worker/src/answer.py\n"
            "--- a/worker/src/answer.py\n+++ b/worker/src/answer.py\n"
            "@@ -1 +1 @@\n-answer = 1\n+answer = 42\n\n"
            "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
            "--- a/tests/test_answer.py\n+++ b/tests/test_answer.py\n"
            "@@ -1 +1 @@\n-assert 'answer = 1' in open('worker/src/answer.py').read()\n"
            "+assert 'answer = 42' in open('worker/src/answer.py').read()\n"
        )
        normalized = workspace.normalize_patch_file_separators(patch_text)
        self.assertNotIn("@@ -1 +1 @@\n-answer = 1\n+answer = 42\n\ndiff --git", normalized)
        patch_path = Path(self.temp.name) / "fixture.patch"
        patch_path.write_text(normalized, encoding="utf-8")
        subprocess.run(["git", "apply", "--check", str(patch_path)], cwd=self.target, check=True)
        subprocess.run(["git", "apply", str(patch_path)], cwd=self.target, check=True)
        self.assertEqual("answer = 42\n", source.read_text(encoding="utf-8"))
        self.assertIn("answer = 42", test_file.read_text(encoding="utf-8"))

    def test_allowlisted_commands_really_execute_and_capture_results(self):
        self._command("npm")
        gradle = self.target / "gradlew"
        gradle.write_text(
            "#!/bin/sh\n"
            f'printf "gradlew %s\\n" "$*" >> {shlex.quote(str(self.log))}\n'
            'echo "executed gradlew"\nexit 0\n',
            encoding="utf-8",
        )
        gradle.chmod(0o755)

        (self.target / "tests").mkdir()
        (self.target / "tests" / "test_validation_smoke.py").write_text(
            "import unittest\nclass Smoke(unittest.TestCase):\n    def test_python_runner_executes(self): self.assertTrue(True)\n",
            encoding="utf-8",
        )
        result = workspace.validate(
            {"checks": ["python_tests", "worker_tests", "android_unit", "android_build"]},
            self.mission,
            _allow_local_execution_for_test=True,
        )

        self.assertTrue(result["ok"])
        self.assertEqual(5, len(result["results"]))
        self.assertTrue(all(item["exit_code"] == 0 for item in result["results"]))
        self.assertEqual(
            ["--prefix worker test", "--prefix worker run typecheck",
             "gradlew testDebugUnitTest --no-daemon",
             "gradlew assembleDebug --no-daemon"],
            self.log.read_text(encoding="utf-8").splitlines(),
        )
        self.assertTrue(all("executed" in item["output"] for item in result["results"][1:]))
        self.assertIn("Ran 1 test", result["results"][0]["output"])

    def test_missing_worker_dependencies_install_without_lifecycle_scripts(self):
        worker = self.target / "worker"
        worker.mkdir()
        (worker / "package.json").write_text('{"name":"validation-fixture"}', encoding="utf-8")
        self._command("npm")

        result = workspace.validate(
            {"checks": ["worker_tests"]}, self.mission,
            _allow_local_execution_for_test=True,
        )

        self.assertTrue(result["ok"], result)
        self.assertEqual(3, len(result["results"]))
        self.assertEqual("worker_install", result["results"][0]["check"])
        self.assertIn("--ignore-scripts", result["results"][0]["command"])
        self.assertIn("--no-package-lock", result["results"][0]["command"])
        self.assertEqual(
            [
                "--prefix worker install --no-package-lock --no-audit --no-fund --ignore-scripts",
                "--prefix worker test",
                "--prefix worker run typecheck",
            ],
            self.log.read_text(encoding="utf-8").splitlines(),
        )

    def test_configured_supervisor_adapter_accepts_only_verified_revision_bound_guest_evidence(self):
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.target,
                              check=True, text=True, capture_output=True).stdout.strip()
        calls = []
        def executor(**kwargs):
            calls.append(kwargs)
            return {
                "state": "verified", "mission_id": self.mission["id"],
                "attempt_id": "attempt-validation-001", "base_revision": base,
                "revision": base, "workspace_digest": "f" * 64, "checks": ["python_tests"],
                "results": [{"check": "python_tests", "profile": "python-tests",
                             "exit_code": 0, "output": "Ran 1 test"}],
                "receipt": {"signature": "supervisor-verified-receipt", "workspace_digest": "f" * 64},
            }
        workspace.configure_secure_validation_executor(executor)
        try:
            with patch.object(
                workspace._LEDGER, "load_mission",
                return_value={"execution_approval": {"mission_id": self.mission["id"], "attempt_id": "attempt-validation-001", "task_id": "specialist-voice", "command_profile": "python-tests"},
                              "tasks": [{"id": "specialist-voice", "status": "running"}]},
            ):
                result = workspace.validate({"checks": ["python_tests"]}, self.mission)
        finally:
            workspace.configure_secure_validation_executor(None)
        self.assertTrue(result["ok"], result)
        self.assertEqual("attempt-validation-001", result["attempt_id"])
        self.assertEqual(base, result["revision"])
        self.assertEqual(1, len(calls))
        self.assertEqual(self.target, calls[0]["target"])
        self.assertEqual(["python-tests"], calls[0]["profiles"])
        self.assertEqual("specialist-voice", calls[0]["mission"]["execution_approval"]["task_id"])
        self.assertEqual("specialist-voice", calls[0]["mission"]["tasks"][0]["id"])
        self.assertRegex(result["receipt_sha256"], r"^[0-9a-f]{64}$")

    def test_approved_worker_specialist_profile_reaches_secure_guest_executor(self):
        base = subprocess.run(
            ["git", "rev-parse", "HEAD"], cwd=self.target,
            check=True, text=True, capture_output=True,
        ).stdout.strip()
        calls = []

        def executor(**kwargs):
            calls.append(kwargs)
            return {
                "state": "verified",
                "mission_id": self.mission["id"],
                "attempt_id": "attempt-worker-specialist-001",
                "base_revision": base,
                "revision": base,
                "workspace_digest": "a" * 64,
                "checks": ["worker_specialist_tests"],
                "results": [{
                    "check": "worker_specialist_tests",
                    "profile": "worker-specialists",
                    "exit_code": 0,
                    "output": "Worker specialist integration checks passed.",
                }],
                "receipt": {
                    "signature": "supervisor-verified-receipt",
                    "workspace_digest": "a" * 64,
                },
            }

        workspace.configure_secure_validation_executor(executor)
        try:
            with patch.object(
                workspace._LEDGER,
                "load_mission",
                return_value={
                    "execution_approval": {
                        "mission_id": self.mission["id"],
                        "attempt_id": "attempt-worker-specialist-001",
                        "task_id": "specialist-voice",
                        "command_profile": "worker-specialists",
                    },
                    "tasks": [{"id": "specialist-voice", "status": "running"}],
                },
            ):
                result = workspace.validate(
                    {"checks": ["worker_specialist_tests"]}, self.mission
                )
        finally:
            workspace.configure_secure_validation_executor(None)

        self.assertTrue(result["ok"], result)
        self.assertEqual("attempt-worker-specialist-001", result["attempt_id"])
        self.assertEqual(["worker_specialist_tests"], calls[0]["checks"])
        self.assertEqual(["worker-specialists"], calls[0]["profiles"])
        self.assertEqual(self.target, calls[0]["target"])
        self.assertRegex(result["receipt_sha256"], r"^[0-9a-f]{64}$")

    def test_configured_supervisor_adapter_rejects_unverified_or_wrong_revision_evidence(self):
        base = subprocess.run(["git", "rev-parse", "HEAD"], cwd=self.target,
                              check=True, text=True, capture_output=True).stdout.strip()
        payload = {
            "state": "verified", "mission_id": self.mission["id"],
            "attempt_id": "attempt-validation-002", "base_revision": base,
            "revision": "f" * 40, "workspace_digest": "a" * 64,
            "checks": ["python_tests"],
            "results": [{"check": "python_tests", "profile": "python-tests",
                         "exit_code": 0, "output": "Ran 1 test"}],
            "receipt": {"signature": "supervisor-verified-receipt", "workspace_digest": "a" * 64},
        }
        workspace.configure_secure_validation_executor(lambda **_kwargs: payload)
        try:
            with patch.object(
                workspace._LEDGER, "load_mission",
                return_value={"execution_approval": {"mission_id": self.mission["id"], "attempt_id": "attempt-validation-002", "task_id": "specialist-voice", "command_profile": "python-tests"},
                              "tasks": [{"id": "specialist-voice", "status": "running"}]},
            ):
                result = workspace.validate({"checks": ["python_tests"]}, self.mission)
        finally:
            workspace.configure_secure_validation_executor(None)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("approved source revision", result["error"])

    def test_secure_executor_does_not_claim_unqualified_worker_or_android_profiles(self):
        calls = []
        workspace.configure_secure_validation_executor(lambda **kwargs: calls.append(kwargs))
        try:
            result = workspace.validate({"checks": ["worker_tests"]}, self.mission)
        finally:
            workspace.configure_secure_validation_executor(None)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("worker_tests", result["error"])
        self.assertEqual([], calls)

    def test_validation_fails_closed_without_qualified_firecracker_executor(self):
        self._command("npm")
        result = workspace.validate({"checks": ["worker_tests"]}, self.mission)
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("Secure Firecracker execution is not provisioned", result["error"])
        self.assertEqual([], result["results"])
        self.assertFalse(self.log.exists())

    def test_validation_subprocess_disables_python_bytecode_artifacts(self):
        self.assertEqual("1", workspace._safe_subprocess_environment()["PYTHONDONTWRITEBYTECODE"])

    def test_android_validation_blocks_closed_without_an_sdk(self):
        with patch.dict(os.environ, {"ANDROID_HOME": "", "ANDROID_SDK_ROOT": ""}):
            result = workspace.validate(
                {"checks": ["android_unit", "android_build"]}, self.mission,
                _allow_local_execution_for_test=True,
            )
        self.assertFalse(result["ok"])
        self.assertTrue(result["blocked"])
        self.assertIn("no configured Android SDK", result["error"])
        self.assertEqual([], result["results"])

    def test_first_nonzero_exit_stops_the_validation_sequence(self):
        self._command("npm", exit_code=7)
        gradle = self.target / "gradlew"
        gradle.write_text("#!/bin/sh\necho should-not-run\nexit 0\n", encoding="utf-8")
        gradle.chmod(0o755)

        result = workspace.validate(
            {"checks": ["worker_tests", "android_unit"]}, self.mission,
            _allow_local_execution_for_test=True,
        )

        self.assertFalse(result["ok"])
        self.assertEqual(1, len(result["results"]))
        self.assertEqual(7, result["results"][0]["exit_code"])
        self.assertEqual("--prefix worker test", self.log.read_text(encoding="utf-8").strip())


if __name__ == "__main__":
    unittest.main()
