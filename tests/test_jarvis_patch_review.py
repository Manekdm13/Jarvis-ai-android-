import importlib.util
import subprocess
import tempfile
import unittest
import json
from unittest.mock import patch
from pathlib import Path

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_self_improvement_workspace.py"
SPEC = importlib.util.spec_from_file_location("jarvis_workspace_review_tests", MODULE_PATH)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class PreTestPatchReviewTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "repo"
        (self.root / "worker" / "src").mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=self.root, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS tests"], cwd=self.root, check=True)
        self.source = self.root / "worker" / "src" / "sample.ts"
        self.source.write_text("export const answer = 1;\n")
        subprocess.run(["git", "add", "."], cwd=self.root, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=self.root, check=True)
        self.mission = {"id": "review-test", "allowed_paths": ["worker/src"]}
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.root, text=True).strip()

    def tearDown(self):
        self.temp.cleanup()

    def test_multifile_model_patch_with_bare_hunks_applies_cleanly(self):
        workspaces = self.root.parent / "workspaces"
        target = workspaces / "multifile-patch"
        (target / "worker" / "src").mkdir(parents=True)
        (target / "tests").mkdir()
        subprocess.run(["git", "init", "-q", str(target)], check=True)
        subprocess.run(["git", "config", "user.email", "jarvis-test@example.invalid"], cwd=target, check=True)
        subprocess.run(["git", "config", "user.name", "JARVIS tests"], cwd=target, check=True)
        (target / "worker" / "src" / "answer.py").write_text("answer = 1\n", encoding="utf-8")
        (target / "tests" / "test_answer.py").write_text(
            "import unittest\nfrom pathlib import Path\n"
            "class AnswerTests(unittest.TestCase):\n"
            "    def test_answer(self):\n"
            "        self.assertIn('answer = 1', Path('worker/src/answer.py').read_text())\n",
            encoding="utf-8",
        )
        subprocess.run(["git", "add", "."], cwd=target, check=True)
        subprocess.run(["git", "commit", "-qm", "fixture"], cwd=target, check=True)
        mission = {
            "id": "multifile-patch",
            "allowed_paths": ["worker/src", "tests"],
            "max_changed_files": 2,
        }
        patch_text = (
            "diff --git a/worker/src/answer.py b/worker/src/answer.py\n"
            "--- a/worker/src/answer.py\n"
            "+++ b/worker/src/answer.py\n"
            "@@\n-answer = 1\n+answer = 42\n\n"
            "diff --git a/tests/test_answer.py b/tests/test_answer.py\n"
            "--- a/tests/test_answer.py\n"
            "+++ b/tests/test_answer.py\n"
            "@@\n"
            "-        self.assertIn('answer = 1', Path('worker/src/answer.py').read_text())\n"
            "+        self.assertIn('answer = 42', Path('worker/src/answer.py').read_text())\n"
        )
        # The live gateway can serialize newlines as literal backslash-n text.
        # Review and apply must run the same constrained normalizer on this form.
        patch_text = patch_text.replace("\\n", r"\\n")
        with patch.object(workspace, "WORKSPACES", workspaces):
            review = workspace.review_patch_before_apply(patch_text, mission)
            self.assertTrue(review["ok"], review)
            self.assertEqual(["tests/test_answer.py", "worker/src/answer.py"], review["changed_files"])
            result = workspace.apply_patch({"patch": patch_text}, mission)
        self.assertEqual(
            ["tests/test_answer.py", "worker/src/answer.py"],
            sorted(result["paths"]),
        )
        self.assertIn("answer = 42", (target / "worker" / "src" / "answer.py").read_text())
        self.assertIn("answer = 42", (target / "tests" / "test_answer.py").read_text())

    def test_safe_patch_passes_pretest_review(self):
        self.source.write_text("export const answer = 42;\n")
        result = workspace.review_before_tests(self.root, self.mission)
        self.assertTrue(result["ok"], result["findings"])
        self.assertEqual(["worker/src/sample.ts"], result["changed_files"])

    def test_dangerous_added_code_is_rejected_before_tests(self):
        self.source.write_text("export const answer = " + "ev" + "al" + '("1 + 1");\n')
        result = workspace.review_before_tests(self.root, self.mission)
        self.assertFalse(result["ok"])
        self.assertIn("dynamic_code_execution", {item["rule"] for item in result["findings"]})

    def test_untracked_files_are_included_in_review(self):
        new_file = self.root / "worker" / "src" / "network.ts"
        new_file.write_text("const agent = { rejectUnauthorized: false };\n")
        result = workspace.review_before_tests(self.root, self.mission)
        self.assertFalse(result["ok"])
        self.assertIn("tls_verification_disabled", {item["rule"] for item in result["findings"]})
        self.assertIn("worker/src/network.ts", result["changed_files"])

    def test_test_assertion_removal_is_rejected_per_file(self):
        diff = (
            "diff --git a/tests/example.test.ts b/tests/example.test.ts\n"
            "--- a/tests/example.test.ts\n"
            "+++ b/tests/example.test.ts\n"
            "@@ -1,2 +1,1 @@\n"
            "-assert.equal(actual, expected);\n"
            "-expect(result).toBe(true);\n"
            "+expect(result).toBeTruthy();\n"
        )
        findings = workspace._PATCH_REVIEW.review_diff(diff)
        self.assertIn("test_assertion_regression", {item["rule"] for item in findings})

    def test_autonomous_executor_rejects_patch_before_starting_tests(self):
        mission = {
            "id": "review-gate-mission",
            "approved_by_user": True,
            "created_at_ms": int(__import__("time").time() * 1000) - 1000,
            "expires_at_ms": int(__import__("time").time() * 1000) + 60000,
            "max_changed_files": 2,
            "max_build_minutes": 1,
            "allowed_paths": ["worker/src", "tests"],
            "goal": "Verify pre-test review blocks unsafe generated code",
        }
        unsafe = "ev" + "al"
        patch_text = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            "-export const answer = 1;\n"
            '+export const answer = ' + unsafe + '("1 + 1");\n'
            "diff --git a/tests/test_pretest_review.py b/tests/test_pretest_review.py\n"
            "--- /dev/null\n"
            "+++ b/tests/test_pretest_review.py\n"
            "@@ -0,0 +1,2 @@\n"
            "+def test_pretest_review_fixture():\n"
            "+    assert True\n"
        )
        replies = [
            json.dumps({"summary": "Unsafe fixture", "patch": patch_text}),
            json.dumps({"summary": "No safe repair available", "patch": ""}),
        ]
        ledger_root = self.workspaces if hasattr(self, "workspaces") else self.root.parent / "ledger"
        with patch.object(workspace, "ROOT", self.root), \
             patch.object(workspace, "WORKSPACES", self.root.parent / "workspaces"), \
             patch.object(workspace, "MISSION_LEDGER_ROOT", ledger_root), \
             patch.object(workspace, "ask_model", side_effect=replies), \
             patch.object(workspace, "validate") as validator:
            result = workspace.autonomous_improve({"base_revision": self.base}, mission)
        validator.assert_not_called()
        self.assertFalse(result["ok"])
        self.assertIn("pre_implementation_review", result["attempts"][0])
        self.assertFalse(result["attempts"][0]["pre_implementation_review"]["ok"])

    def test_whitespace_diagnostics_block_pretest_review(self):
        findings = workspace._PATCH_REVIEW.review_diff(
            "diff --git a/worker/src/a.ts b/worker/src/a.ts\n"
            "--- a/worker/src/a.ts\n"
            "+++ b/worker/src/a.ts\n"
            "@@ -1 +1 @@\n"
            "-const a = 1;\n"
            "+const a = 2;\n",
            "worker/src/a.ts:2: trailing whitespace.",
        )
        self.assertIn("diff_whitespace_error", {item["rule"] for item in findings})

    def test_empty_diff_fails_closed(self):
        findings = workspace._PATCH_REVIEW.review_diff("")
        self.assertIn("empty_review_diff", {item["rule"] for item in findings})

    def test_security_rules_ignore_removed_lines(self):
        diff = (
            "diff --git a/worker/src/sample.ts b/worker/src/sample.ts\n"
            "--- a/worker/src/sample.ts\n"
            "+++ b/worker/src/sample.ts\n"
            "@@ -1 +1 @@\n"
            '-const old = ' + "ev" + 'al("1");\n'
            "+export const answer = 2;\n"
        )
        self.assertEqual([], workspace._PATCH_REVIEW.review_diff(diff))


if __name__ == "__main__":
    unittest.main()
