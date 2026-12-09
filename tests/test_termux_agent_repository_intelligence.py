import importlib.util
import tempfile
import unittest
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_repository_intelligence.py"
SPEC = importlib.util.spec_from_file_location("jarvis_repository_intelligence", MODULE_PATH)
scanner = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(scanner)


class RepositoryIntelligenceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        self.root.mkdir()
        (self.root / "settings.gradle.kts").write_text('include(":app", ":worker")', encoding="utf-8")
        (self.root / "app/src/main/java/demo").mkdir(parents=True)
        (self.root / "app/src/test/java/demo").mkdir(parents=True)
        (self.root / "app/src/main/java/demo/Main.kt").write_text(
            "package demo.app\\nimport kotlin.collections.List\\nclass Main", encoding="utf-8"
        )
        (self.root / "app/src/test/java/demo/MainTest.kt").write_text(
            "package demo.app\\nclass MainTest", encoding="utf-8"
        )
        (self.root / ".env").write_text("PRIVATE=do-not-read", encoding="utf-8")
        (self.root / "service-token.json").write_text('{"token":"secret"}', encoding="utf-8")
        (self.root / "build").mkdir()
        (self.root / "build/generated.kt").write_text("class Generated", encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def test_indexes_structure_and_excludes_secrets_and_build_outputs(self):
        result = scanner.build_index(self.root)
        paths = {item["path"] for item in result["files"]}
        self.assertIn("app/src/main/java/demo/Main.kt", paths)
        self.assertIn("app/src/test/java/demo/MainTest.kt", paths)
        self.assertNotIn(".env", paths)
        self.assertNotIn("service-token.json", paths)
        self.assertFalse(any(path.startswith("build/") for path in paths))
        self.assertEqual([":app", ":worker"], result["gradle_modules"])
        self.assertEqual("demo.app", result["kotlin_packages"]["app/src/main/java/demo/Main.kt"])
        self.assertIn("kotlin.collections.List",
                      result["kotlin_imports"]["app/src/main/java/demo/Main.kt"])
        self.assertEqual(1, result["summary"]["test_file_count"])
        self.assertEqual(2, result["summary"]["excluded_secret_path_count"])

    def test_scan_budget_fails_closed(self):
        with self.assertRaises(scanner.IndexError):
            scanner.build_index(self.root, max_files=1)

    def test_symlinked_source_is_not_followed(self):
        outside = Path(self.temp.name) / "outside.kt"
        outside.write_text("package outside", encoding="utf-8")
        link = self.root / "linked.kt"
        try:
            link.symlink_to(outside)
        except OSError:
            self.skipTest("Symlinks are unavailable on this runner.")
        result = scanner.build_index(self.root)
        self.assertNotIn("linked.kt", {item["path"] for item in result["files"]})


if __name__ == "__main__":
    unittest.main()
