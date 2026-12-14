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

    def static_site_files(self):
        return {
            "index.html": """<!doctype html>
<html lang="en">
<head>
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Sample Project</title>
  <link rel="stylesheet" href="styles.css">
</head>
<body>
  <main>
    <h1>Sample Project</h1>
    <button id="toggle" type="button">Toggle details</button>
    <p id="details">Project details</p>
    <img src="assets/mark.svg" alt="Project mark">
  </main>
  <script src="app.js"></script>
</body>
</html>
""",
            "styles.css": "body { font-family: sans-serif; } @media (max-width: 600px) { main { padding: 1rem; } }",
            "app.js": "document.querySelector('#toggle').addEventListener('click', () => document.body.classList.toggle('active'));",
            "README.md": "Preview this website with: python -m http.server 8000",
            "assets/mark.svg": "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 10 10'><circle cx='5' cy='5' r='4'/></svg>",
            "tests/test_site.py": "import unittest\nclass SiteTest(unittest.TestCase):\n    def test_page_exists(self):\n        self.assertTrue(True)\n",
        }

    def test_static_website_checks_pass_without_executing_project_code(self):
        files = self.static_site_files()
        files["tests/test_site.py"] = (
            "from pathlib import Path\n"
            "(Path(__file__).parent / 'executed.marker').write_text('should not run')\n"
            "import unittest\n"
            "class SiteTest(unittest.TestCase):\n"
            "    def test_page_exists(self):\n"
            "        self.assertTrue(True)\n"
        )
        developer.write_files(self.mission, files)
        result = developer.validate_static_website(self.mission)
        self.assertTrue(result["ok"], result)
        self.assertEqual("static_checks_passed_runtime_not_executed", result["status"])
        self.assertFalse(result["runtime_executed"])
        self.assertFalse((self.workspace / "tests" / "executed.marker").exists())

    def test_validate_workspace_reports_static_checks_but_still_blocks_runtime_execution(self):
        files = self.static_site_files()
        files["tests/test_site.py"] = (
            "from pathlib import Path\n"
            "(Path(__file__).parent / 'executed.marker').write_text('should not run')\n"
            "import unittest\n"
            "class SiteTest(unittest.TestCase):\n"
            "    def test_page_exists(self):\n"
            "        self.assertTrue(True)\n"
        )
        developer.write_files(self.mission, files)
        result = developer.validate_workspace(self.mission, ["node_test"])
        self.assertFalse(result["ok"])
        self.assertEqual("blocked_sandbox_unavailable", result["status"])
        self.assertTrue(result["static_validation"]["ok"], result["static_validation"])
        self.assertFalse(result["static_validation"]["runtime_executed"])
        self.assertFalse((self.workspace / "tests" / "executed.marker").exists())

    def test_execute_reports_runtime_sandbox_block_as_processed_not_passed(self):
        developer.write_files(self.mission, self.static_site_files())
        result = developer.execute("developer_validate", {
            "mission_id": self.mission, "checks": ["node_test"],
        })
        self.assertTrue(result["ok"])
        self.assertEqual("blocked_sandbox_unavailable", result["status"])
        self.assertFalse(result["validation_passed"])
        self.assertTrue(result["static_validation_passed"])

    def test_static_website_rejects_remote_assets_and_missing_alt_text(self):
        files = self.static_site_files()
        files["index.html"] = files["index.html"].replace(
            'src="assets/mark.svg" alt="Project mark"',
            'src="https://example.invalid/mark.svg"',
        )
        developer.write_files(self.mission, files)
        result = developer.validate_static_website(self.mission)
        self.assertFalse(result["ok"])
        self.assertTrue(any("Remote or unsafe" in error or "alt text" in error for error in result["errors"]))

    def test_static_website_rejects_invalid_test_syntax_and_symlinks(self):
        files = self.static_site_files()
        files["tests/test_site.py"] = "class Broken(unittest.TestCase):\n    def test_broken(:\n        pass\n"
        developer.write_files(self.mission, files)
        result = developer.validate_static_website(self.mission)
        self.assertFalse(result["ok"])
        self.assertTrue(any("invalid Python syntax" in error for error in result["errors"]))

        outside = Path(self.temp.name) / "outside.svg"
        outside.write_text("<svg/>")
        (self.workspace / "linked.svg").symlink_to(outside)
        with self.assertRaises(developer.DeveloperWorkspaceError):
            developer.validate_static_website(self.mission)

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

    def test_rejects_symbolic_link_workspace_roots(self):
        outside = Path(self.temp.name) / "outside-root"
        outside.mkdir()
        link = Path(self.temp.name) / "workspace-link"
        link.symlink_to(outside, target_is_directory=True)
        original = developer.WORKSPACE_ROOT
        developer.WORKSPACE_ROOT = link
        try:
            with self.assertRaises(developer.DeveloperWorkspaceError):
                developer.create_workspace("mission-through-link")
        finally:
            developer.WORKSPACE_ROOT = original
        self.assertFalse((outside / "mission-through-link").exists())

    def test_enforces_cumulative_workspace_file_and_byte_budgets(self):
        first_batch = {f"batch-one/file-{index}.txt": "x" for index in range(60)}
        developer.write_files(self.mission, first_batch)
        second_batch = {f"batch-two/file-{index}.txt": "x" for index in range(41)}
        with self.assertRaisesRegex(developer.DeveloperWorkspaceError, "100-file"):
            developer.write_files(self.mission, second_batch)

        developer.create_workspace("mission-byte-budget")
        byte_workspace = "mission-byte-budget"
        developer.write_files(byte_workspace, {
            "part-a.bin": "a" * 200_000,
            "part-b.bin": "b" * 200_000,
            "part-c.bin": "c" * 200_000,
            "part-d.bin": "d" * 200_000,
        })
        with self.assertRaisesRegex(developer.DeveloperWorkspaceError, "1 MB"):
            developer.write_files(byte_workspace, {
                "part-e.bin": "e" * 150_000,
                "part-f.bin": "f" * 150_000,
            })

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
