import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch
import subprocess

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import jarvis_developer_studio as studio


class DeveloperStudioTests(unittest.TestCase):
    def create_site(self, root, html=None):
        project = root / "projects" / "demo"
        (project / "tests").mkdir(parents=True)
        (project / "index.html").write_text(
            html or (
                '<!doctype html><html lang="en"><head><title>Demo</title>'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<link rel="stylesheet" href="styles.css"></head><body>'
                '<main><h1>Demo site</h1></main><script src="app.js"></script>'
                '</body></html>'
            ),
            encoding="utf-8",
        )
        (project / "styles.css").write_text(
            "body { margin: 0; } @media (max-width: 600px) { body { padding: 1rem; } }\n",
            encoding="utf-8",
        )
        (project / "app.js").write_text(
            'document.addEventListener("DOMContentLoaded", () => {});\n',
            encoding="utf-8",
        )
        (project / "README.md").write_text(
            "# Demo\nOpen index.html or run python -m http.server from this directory.\n",
            encoding="utf-8",
        )
        (project / "tests" / "test_site.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class SiteTests(unittest.TestCase):\n"
            "    def test_site_entry_exists(self):\n"
            "        self.assertTrue(Path('projects/demo/index.html').is_file())\n",
            encoding="utf-8",
        )
        return project

    def test_slugify_project_name_is_safe_and_bounded(self):
        self.assertEqual("my-food-site", studio.slugify("../../My Food Site"))
        self.assertLessEqual(len(studio.slugify("x" * 100)), 48)
        with self.assertRaises(studio.DeveloperStudioError):
            studio.slugify("!!!")

    def test_safe_project_root_rejects_traversal_and_symlink_parent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            with self.assertRaises(studio.DeveloperStudioError):
                studio.safe_project_root(root, "projects/../outside")
            outside = root / "outside"
            outside.mkdir()
            (root / "projects").symlink_to(outside, target_is_directory=True)
            with self.assertRaises(studio.DeveloperStudioError):
                studio.safe_project_root(root, "projects/demo")

    def test_site_validator_checks_html_assets_node_and_project_tests(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.create_site(root)
            completed = [
                subprocess.CompletedProcess(["node", "--check"], 0, stdout="syntax ok\n", stderr=""),
                subprocess.CompletedProcess(["python", "-m", "unittest"], 0, stdout="Ran 1 test in 0.001s\nOK\n", stderr=""),
            ]
            with patch.object(studio.shutil, "which", return_value="/usr/bin/node"), \
                 patch.object(studio.workspace, "run", side_effect=completed) as run:
                result = studio.validate_site(root, "projects/demo", {"max_build_minutes": 2})
            self.assertTrue(result["ok"], result)
            self.assertEqual(["app.js", "index.html", "README.md", "styles.css", "tests/test_site.py"], result["files"])
            self.assertEqual(2, run.call_count)

    def test_site_validator_rejects_remote_script_assets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = (
                '<html lang="en"><head><title>Demo</title>'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<link rel="stylesheet" href="styles.css"></head><body><main><h1>Demo</h1></main>'
                '<script src="https://evil.example/app.js"></script></body></html>'
            )
            self.create_site(root, html)
            result = studio.validate_site(root, "projects/demo", {"max_build_minutes": 2})
            self.assertFalse(result["ok"])
            self.assertIn("Remote or unsafe script", result["error"])

    def test_site_validator_rejects_images_without_alt_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = (
                '<html lang="en"><head><title>Demo</title>'
                '<meta name="viewport" content="width=device-width, initial-scale=1">'
                '<link rel="stylesheet" href="styles.css"></head><body><main><h1>Demo</h1>'
                '<img src="hero.svg"></main><script src="app.js"></script></body></html>'
            )
            project = self.create_site(root, html)
            (project / "hero.svg").write_text("<svg></svg>", encoding="utf-8")
            result = studio.validate_site(root, "projects/demo", {"max_build_minutes": 2})
            self.assertFalse(result["ok"])
            self.assertIn("alt", result["error"])

    def test_package_site_excludes_secrets_and_python_caches(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            project = self.create_site(root)
            (project / ".env").write_text("SECRET=do-not-package", encoding="utf-8")
            (project / "__pycache__").mkdir()
            (project / "__pycache__" / "module.pyc").write_bytes(b"cache")
            with patch.object(studio, "ARTIFACTS", root / "artifacts"):
                artifact = studio.package_site(project, "demo", "mission-123")
            with zipfile.ZipFile(artifact) as archive:
                names = archive.namelist()
            self.assertIn("demo/index.html", names)
            self.assertFalse(any(name.endswith(".env") or "__pycache__" in name for name in names))


if __name__ == "__main__":
    unittest.main()
