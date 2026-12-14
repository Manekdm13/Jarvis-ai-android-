import importlib.util
import os
import tempfile
import unittest
from pathlib import Path

MODULE = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_developer_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_developer_workspace", MODULE)
developer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(developer)


class DeveloperWorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        developer.WORKSPACE_ROOT = Path(self.temp.name) / "workspaces"
        self.mission = "mission-test-01"
        developer.create_workspace(self.mission)
        self.workspace = developer.WORKSPACE_ROOT / self.mission

    def tearDown(self):
        self.temp.cleanup()

    def test_create_inspect_and_write_multiple_project_files(self):
        result = developer.write_files(self.mission, {
            "package.json": '{"scripts":{"test":"node --test"}}',
            "src/index.js": "export const answer = 42;\n",
        })
        self.assertTrue(result["ok"])
        inspected = developer.inspect_workspace(self.mission)
        self.assertEqual(inspected["file_count"], 2)
        self.assertEqual({item["path"] for item in inspected["files"]},
                         {"package.json", "src/index.js"})

    def test_rejects_absolute_traversal_and_backslash_paths(self):
        for path in ("/tmp/escape", "../escape", "src/../../escape", "src//escape", "src/./escape", "src\\escape", "C:/escape"):
            with self.subTest(path=path):
                with self.assertRaises(developer.DeveloperWorkspaceError):
                    developer.write_files(self.mission, {path: "unsafe"})

    def test_rejects_credentials_and_private_key_files(self):
        for path in (".env", ".env.production", "secrets/token.txt",
                     "config/credentials.json", "signing/release.keystore",
                     "certs/client.pem", ".git/config"):
            with self.subTest(path=path):
                with self.assertRaises(developer.DeveloperWorkspaceError):
                    developer.write_files(self.mission, {path: "secret"})

    def test_rejects_symlink_escape(self):
        outside = Path(self.temp.name) / "outside"
        outside.mkdir()
        (self.workspace / "linked").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.write_files(self.mission, {"linked/pwned.txt": "no"})
        self.assertFalse((outside / "pwned.txt").exists())

    def test_rejects_oversized_and_excessive_file_batches(self):
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.write_files(self.mission, {"large.txt": "x" * (developer.MAX_FILE_BYTES + 1)})
        too_many = {f"file-{index}.txt": "x" for index in range(developer.MAX_FILES + 1)}
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.write_files(self.mission, too_many)

    def test_rejects_unknown_commands_before_subprocess_execution(self):
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.validate_workspace(self.mission, ["sh -c id"])
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.validate_workspace(self.mission, ["node_test", "node_build", "node_typecheck",
                                                        "python_unittest", "android_build"])

    def test_validation_fails_closed_without_an_os_sandbox(self):
        (self.workspace / "package.json").write_text('{"scripts":{"test":"node --test"}}')
        original = developer.subprocess.run

        def forbidden_run(*args, **kwargs):
            raise AssertionError("Untrusted project code must not run without an OS sandbox.")

        developer.subprocess.run = forbidden_run
        try:
            result = developer.validate_workspace(self.mission, ["node_test"])
        finally:
            developer.subprocess.run = original
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "blocked_sandbox_unavailable")
        self.assertTrue(result["results"][0]["skipped"])
        self.assertIn("OS-level sandbox", result["results"][0]["error"])


    def test_validation_never_executes_even_when_project_manifest_exists(self):
        (self.workspace / "package.json").write_text('{"scripts":{"build":"node build.js"}}')
        result = developer.validate_workspace(self.mission, ["node_build"])
        self.assertFalse(result["ok"])
        self.assertEqual(result["status"], "blocked_sandbox_unavailable")
        self.assertTrue(result["results"][0]["skipped"])
        self.assertIn("Project code was not executed", result["results"][0]["error"])


if __name__ == "__main__":
    unittest.main()
