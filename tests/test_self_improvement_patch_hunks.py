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


class ModelPatchHunkCountTests(unittest.TestCase):
    def test_recounts_syntactically_valid_but_inaccurate_hunk_ranges(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-patch-hunk-test-") as temporary:
            root = Path(temporary)
            source = root / "worker" / "src" / "answer.py"
            source.parent.mkdir(parents=True)
            source.write_text("answer = 1\n", encoding="utf-8")
            subprocess.run(["git", "init", "-q", str(root)], check=True)
            subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=root, check=True)
            subprocess.run(["git", "config", "user.name", "JARVIS patch test"], cwd=root, check=True)
            subprocess.run(["git", "add", "."], cwd=root, check=True)
            subprocess.run(["git", "commit", "-qm", "fixture"], cwd=root, check=True)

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
            subprocess.run(
                ["git", "apply", "--check", "--recount", "-"],
                cwd=root, input=normalized, text=True, check=True,
            )
            subprocess.run(
                ["git", "apply", "--recount", "-"],
                cwd=root, input=normalized, text=True, check=True,
            )
            self.assertEqual("answer = 42\n", source.read_text(encoding="utf-8"))

    def test_preserves_correct_hunk_header_and_section_context(self):
        with tempfile.TemporaryDirectory(prefix="jarvis-patch-valid-hunk-test-") as temporary:
            root = Path(temporary)
            source = root / "worker" / "src" / "answer.py"
            source.parent.mkdir(parents=True)
            source.write_text("answer = 1\\n", encoding="utf-8")
            mission = {"allowed_paths": ["worker/src"]}
            header = "@@ -1,1 +1,1 @@ keep-header-context"
            patch = (
                "diff --git a/worker/src/answer.py b/worker/src/answer.py\\n"
                "--- a/worker/src/answer.py\\n"
                "+++ b/worker/src/answer.py\\n"
                + header + "\\n"
                "-answer = 1\\n"
                "+answer = 42\\n"
            )
            normalized = workspace.normalize_model_patch_headers(root, patch, mission)
            self.assertIn(header + "\\n", normalized)
            self.assertNotIn("@@ -1,1 +1,1 @@\\n", normalized.replace(header + "\\n", ""))


if __name__ == "__main__":
    unittest.main()
