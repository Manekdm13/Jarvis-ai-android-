import importlib.util
import tempfile
import unittest
from pathlib import Path

REVIEW = Path(__file__).resolve().parents[1] / "scripts" / "jarvis_strict_review_ci.py"
SPEC = importlib.util.spec_from_file_location("jarvis_strict_review_ci_test", REVIEW)
review = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(review)

PATCH_REVIEW = REVIEW.parent / "jarvis_patch_review.py"
PATCH_SPEC = importlib.util.spec_from_file_location("jarvis_patch_review_test", PATCH_REVIEW)
patch_review = importlib.util.module_from_spec(PATCH_SPEC)
PATCH_SPEC.loader.exec_module(patch_review)
review.review_diff = patch_review.review_diff


class StrictReviewCiTests(unittest.TestCase):
    def test_missing_matching_tests_blocks_source_change(self):
        findings = review.review_change_set(["worker/src/new_tool.ts"])
        self.assertIn("missing_regression_test_changes", {item["rule"] for item in findings})

    def test_push_commit_scan_can_run_without_pr_level_test_pairing(self):
        findings = review.review_change_set(
            ["worker/src/new_tool.ts"], require_test_pairing=False,
        )
        self.assertNotIn("missing_regression_test_changes", {item["rule"] for item in findings})

    def test_matching_test_change_satisfies_source_test_pair(self):
        findings = review.review_change_set([
            "worker/src/new_tool.ts", "worker/test/new_tool.test.mjs",
        ])
        self.assertNotIn("missing_regression_test_changes", {item["rule"] for item in findings})

    def test_python_syntax_is_parsed_without_executing_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
            original = review.ROOT
            review.ROOT = root
            try:
                findings = review.review_change_set(["broken.py"])
            finally:
                review.ROOT = original
        self.assertIn("python_static_parse", {item["rule"] for item in findings})

    def test_deleted_python_source_is_not_read_from_the_working_tree(self):
        with tempfile.TemporaryDirectory() as temporary:
            original = review.ROOT
            review.ROOT = Path(temporary)
            try:
                findings = review.review_change_set(
                    ["scripts/removed.py"], require_test_pairing=False,
                )
            finally:
                review.ROOT = original
        self.assertNotIn("python_static_parse", {item["rule"] for item in findings})

    def test_symlinked_python_source_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root.parent / (root.name + "-outside.py")
            outside.write_text("print('not repository source')\n", encoding="utf-8")
            (root / "linked.py").symlink_to(outside)
            original = review.ROOT
            review.ROOT = root
            try:
                findings = review.review_change_set(
                    ["linked.py"], require_test_pairing=False,
                )
            finally:
                review.ROOT = original
                outside.unlink(missing_ok=True)
        self.assertIn("python_source_not_regular", {item["rule"] for item in findings})

    def test_non_python_symlinked_source_is_rejected_from_exact_git_tree(self):
        original_bytes = review.git_bytes

        def fake_git_bytes(*args):
            if args[:2] == ("--literal-pathspecs", "ls-tree"):
                return b"120000 blob " + b"a" * 40 + b"\\tworker/src/link.ts\\0"
            raise AssertionError("Unexpected git byte command: " + repr(args))

        review.git_bytes = fake_git_bytes
        try:
            findings = review.review_change_set(
                ["worker/src/link.ts"], require_test_pairing=False, head_sha="b" * 40,
            )
        finally:
            review.git_bytes = original_bytes
        self.assertIn("changed_path_not_regular", {item["rule"] for item in findings})

    def test_python_git_tree_lookup_treats_pathspec_magic_as_literal(self):
        calls = []
        original_bytes = review.git_bytes
        original_git = review.git

        def fake_git_bytes(*args):
            calls.append(args)
            if args[:2] == ("--literal-pathspecs", "ls-tree"):
                return b"100644 blob " + b"a" * 40 + b"\t:(glob)source.py\0"
            if args == ("cat-file", "blob", "a" * 40):
                return b"VALUE = 1\n"
            raise AssertionError("Unexpected git byte command: " + repr(args))

        def fake_git(*args):
            if args == ("cat-file", "-s", "a" * 40):
                return "10\n"
            raise AssertionError("Unexpected git text command: " + repr(args))

        review.git_bytes = fake_git_bytes
        review.git = fake_git
        try:
            source = review._read_python_source(":(glob)source.py", head_sha="b" * 40)
        finally:
            review.git_bytes = original_bytes
            review.git = original_git
        self.assertEqual("VALUE = 1\n", source)
        self.assertIn(("--literal-pathspecs", "ls-tree", "-z", "b" * 40, "--", ":(glob)source.py"), calls)

    def test_base_resolution_fails_closed_when_no_baseline_is_provided(self):
        with self.assertRaises(RuntimeError):
            review._resolve_base_commit("", "")

    def test_malformed_base_sha_cannot_fall_back_to_another_commit(self):
        with self.assertRaises(RuntimeError):
            review._resolve_base_commit("not-a-commit-sha", "refs/remotes/origin/main")

    def test_noncanonical_git_paths_are_rejected(self):
        findings = review.review_change_set([
            "worker\\..\\secrets.py", "scripts/bad\nname.py",
        ], require_test_pairing=False)
        self.assertGreaterEqual(
            sum(item["rule"] == "unsafe_changed_path" for item in findings), 2,
        )

    def test_high_risk_added_patterns_are_blocked(self):
        cases = [
            ("unsafe_deserialization", "+value = pickle." + "loads(payload)"),
            ("weak_hash", "+digest = hashlib." + "md5(value).hexdigest()"),
            ("tls_verification_bypass", "+context = ssl._create_unverified_" + "context()"),
        ]
        for expected, line in cases:
            diff = (
                "diff --git a/scripts/example.py b/scripts/example.py\n"
                "--- a/scripts/example.py\n"
                "+++ b/scripts/example.py\n"
                "@@ -1 +1 @@\n" + line + "\n"
            )
            with self.subTest(rule=expected):
                self.assertIn(expected, {item["rule"] for item in review.review_diff(diff)})

    def test_deleted_test_file_assertions_are_reviewed(self):
        diff = (
            "diff --git a/tests/test_removed.py b/tests/test_removed.py\n"
            "--- a/tests/test_removed.py\n"
            "+++ /dev/null\n"
            "@@ -1 +0,0 @@\n"
            "-assert result == expected\n"
        )
        self.assertIn(
            "test_assertion_regression",
            {item["rule"] for item in review.review_diff(diff)},
        )

    def test_empty_diff_fails_closed(self):
        self.assertIn("empty_review_diff", {item["rule"] for item in review.review_diff("")})

    def test_live_gateway_signing_secret_is_never_injected_into_pull_request_runs(self):
        workflow = (REVIEW.parents[1] / ".github" / "workflows" / "android.yml").read_text(encoding="utf-8")
        step_names = (
            "Install pinned signing dependency for optional live smoke",
            "Exercise optional signed staging-gateway provider smoke",
        )
        for step_name in step_names:
            start = workflow.index(f"- name: {step_name}")
            end = workflow.find("\n      - name:", start + 1)
            block = workflow[start:] if end < 0 else workflow[start:end]
            self.assertIn("if: >-", block)
            self.assertIn("github.event_name == 'push' && github.ref == 'refs/heads/main'", block)
            self.assertIn("github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'", block)
            self.assertIn("vars.JARVIS_RUN_LIVE_GATEWAY_SMOKE == 'true'", block)
        self.assertEqual(1, workflow.count("JARVIS_CI_PRIVATE_KEY_PEM: ${{ secrets.JARVIS_CI_PRIVATE_KEY_PEM }}"))


if __name__ == "__main__":
    unittest.main()
