from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_patch_hunk_test_workspace", SCRIPT)
workspace = importlib.util.module_from_spec(SPEC)
assert SPEC is not None and SPEC.loader is not None
SPEC.loader.exec_module(workspace)


def init_repo(root: Path, files: dict[str, str]) -> None:
    for relative, content in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "JARVIS patch test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)


class ModelPatchHunkCountTests(unittest.TestCase):
    def test_recounts_syntactically_valid_but_inaccurate_hunk_ranges(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-patch-hunk-test-") as temporary:
            root = Path(temporary)
            init_repo(root, {"worker/src/answer.py": "answer = 1\n"})
            mission = {"allowed_paths": ["worker/src"]}
            patch = (
                "diff --git a/worker/src/answer.py b/worker/src/answer.py\n"
                "--- a/worker/src/answer.py\n"
                "+++ b/worker/src/answer.py\n"
                "@@ -1,9 +1,7 @@\n"
                "-answer = 1\n"
                "+answer = 42\n"
            )
            normalized = workspace.normalize_model_patch_headers(root, patch, mission)
            self.assertIn("@@ -1,1 +1,1 @@", normalized)
            subprocess.run(["git", "apply", "--check", "--recount", "-"], cwd=root, input=normalized, text=True, check=True)
            subprocess.run(["git", "apply", "--recount", "-"], cwd=root, input=normalized, text=True, check=True)
            self.assertEqual("answer = 42\n", (root / "worker/src/answer.py").read_text(encoding="utf-8"))

    def test_preserves_correct_hunk_header_and_section_context(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-patch-valid-hunk-test-") as temporary:
            root = Path(temporary)
            init_repo(root, {"worker/src/answer.py": "answer = 1\n"})
            mission = {"allowed_paths": ["worker/src"]}
            header = "@@ -1,1 +1,1 @@ keep-header-context"
            patch = (
                "diff --git a/worker/src/answer.py b/worker/src/answer.py\n"
                "--- a/worker/src/answer.py\n"
                "+++ b/worker/src/answer.py\n"
                + header + "\n"
                "-answer = 1\n"
                "+answer = 42\n"
            )
            normalized = workspace.normalize_model_patch_headers(root, patch, mission)
            self.assertIn(header + "\n", normalized)
            self.assertNotIn("@@ -1,1 +1,1 @@\n", normalized.replace(header + "\n", ""))

    def test_adds_missing_final_newline_to_multi_file_model_patch(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-patch-final-newline-test-") as temporary:
            root = Path(temporary)
            init_repo(root, {
                "worker/src/answer.py": "answer = 1\n",
                "tests/test_answer.py": "    def test_answer_is_42(self):\n        self.assertIn('answer = 1', Path('worker/src/answer.py').read_text())\n",
            })
            mission = {"allowed_paths": ["worker/src", "tests"]}
            patch = (
                "diff --git a/worker/src/answer.py b/worker/src/answer.py\n"
                "--- a/worker/src/answer.py\n"
                "+++ b/worker/src/answer.py\n"
                "@@ -1 +1 @@\n"
                "-answer = 1\n"
                "+answer = 42\n"
                "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
                "--- a/tests/test_answer.py\n"
                "+++ b/tests/test_answer.py\n"
                "@@ -1,2 +1,2 @@\n"
                "     def test_answer_is_42(self):\n"
                "-        self.assertIn('answer = 1', Path('worker/src/answer.py').read_text())\n"
                "+        self.assertIn('answer = 42', Path('worker/src/answer.py').read_text())"
            )
            self.assertFalse(patch.endswith("\n"))
            normalized = workspace.normalize_model_patch_headers(root, patch, mission)
            self.assertTrue(normalized.endswith("\n"))
            subprocess.run(["git", "apply", "--check", "-"], cwd=root, input=normalized, text=True, check=True)
            subprocess.run(["git", "apply", "-"], cwd=root, input=normalized, text=True, check=True)
            self.assertIn("answer = 42", (root / "worker/src/answer.py").read_text(encoding="utf-8"))
            self.assertIn("answer = 42", (root / "tests/test_answer.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
