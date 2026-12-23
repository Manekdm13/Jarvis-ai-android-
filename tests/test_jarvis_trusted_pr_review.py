import base64
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from jarvis_trusted_pr_review import (
    ReviewError, canonical_changed_path, current_main_pr_numbers,
    decode_python_content, github_api_content_path, parse_workflow_run_event, review_changed_files,
    validate_canonical_pull_request, validate_regular_git_blob_entry, validate_patch_completeness,
)

SHA = "a" * 40
REPO = "Manekdm13/Jarvis-ai-android-"


def event(**overrides):
    run = {
        "id": 12345, "workflow_id": 419457561, "event": "pull_request",
        "status": "completed",
        "name": "Android debug APK, signed installable APK, and emulator tests",
        "head_sha": SHA,
        "html_url": "https://github.com/Manekdm13/Jarvis-ai-android-/actions/runs/12345",
    }
    run.update(overrides)
    return {"action": "completed", "repository": {"full_name": REPO}, "workflow_run": run}


class TrustedReviewTests(unittest.TestCase):
    def test_accepts_only_completed_allowlisted_pull_request_workflow_runs(self):
        run = parse_workflow_run_event(event(), REPO)
        self.assertEqual((run.run_id, run.workflow_id, run.head_sha), (12345, 419457561, SHA))

    def test_rejects_non_pr_and_untrusted_workflow_events(self):
        for payload in (event(event="push"), event(name="attacker-controlled workflow"),
                        event(workflow_id=999999), event(head_sha="not-a-sha")):
            with self.assertRaises(ReviewError):
                parse_workflow_run_event(payload, REPO)
        with self.assertRaises(ReviewError):
            parse_workflow_run_event(event(), "someone/else")

    def test_only_current_head_pull_requests_targeting_main_are_selected(self):
        prs = [
            {"number": 1, "base": {"ref": "main"}, "head": {"sha": SHA}},
            {"number": 2, "base": {"ref": "fix/stacked"}, "head": {"sha": SHA}},
            {"number": 3, "base": {"ref": "main"}, "head": {"sha": "b" * 40}},
        ]
        self.assertEqual(current_main_pr_numbers(prs, SHA), [1])

    def test_canonical_pull_request_must_remain_open_on_exact_main_head(self):
        pr = {
            "number": 9, "state": "open",
            "head": {"sha": SHA, "repo": {"full_name": REPO}},
            "base": {"ref": "main", "repo": {"full_name": REPO}}, "changed_files": 2,
        }
        self.assertEqual(validate_canonical_pull_request(pr, 9, SHA, REPO), (2, REPO))
        variants = (
            {**pr, "state": "closed"},
            {**pr, "head": {"sha": "b" * 40, "repo": {"full_name": REPO}}},
            {**pr, "base": {"ref": "fix/stacked", "repo": {"full_name": REPO}}},
            {**pr, "changed_files": 301},
            {**pr, "base": {"ref": "main", "repo": {"full_name": "someone/else"}}},
            {**pr, "head": {"sha": SHA, "repo": {"full_name": "fork/Jarvis-ai-android-"}}},
        )
        for variant in variants:
            with self.assertRaises(ReviewError):
                validate_canonical_pull_request(variant, 9, SHA, REPO)

    def test_rejects_noncanonical_changed_paths(self):
        for path in ("../secret", "/etc/passwd", "a\\b", "a//b", "a/./b", "a/../b", "a\nb"):
            self.assertFalse(canonical_changed_path(path), path)
        self.assertTrue(canonical_changed_path("worker/src/mission.ts"))

    def test_github_api_content_path_escapes_query_and_fragment_characters(self):
        self.assertEqual(
            "scripts/a%3Fb%23c.py",
            github_api_content_path("scripts/a?b#c.py"),
        )
        with self.assertRaises(ReviewError):
            github_api_content_path("../escape.py")

    def test_requires_regression_tests_for_worker_and_python_sources(self):
        worker_findings = review_changed_files([
            {"filename": "worker/src/mission.ts", "status": "modified", "patch": "@@ -1 +1 @@\n-old\n+new"},
        ], {})
        self.assertIn("missing_regression_test_changes", {f["rule"] for f in worker_findings})
        python_findings = review_changed_files([
            {"filename": "scripts/worker.py", "status": "modified", "patch": "@@ -1 +1 @@\n-old\n+new"},
            {"filename": "tests/test_worker.py", "status": "modified", "patch": "@@ -1 +1 @@\n-old\n+new"},
        ], {"scripts/worker.py": {"type": "file", "path": "scripts/worker.py", "size": 8,
                                  "encoding": "base64", "content": base64.b64encode(b"x = 1\n\n").decode()}})
        self.assertNotIn("missing_regression_test_changes", {f["rule"] for f in python_findings})

    def test_static_review_blocks_unsafe_added_lines_and_missing_patches(self):
        unsafe = review_changed_files([
            {"filename": "worker/src/a.ts", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+const code = " + ("ev" + "al") + "('1');"},
            {"filename": "worker/test/a.test.ts", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+assert.equal(1, 1);"},
        ], {})
        self.assertIn("dynamic_code_execution", {f["rule"] for f in unsafe})
        opaque = review_changed_files([
            {"filename": "worker/src/a.ts", "status": "modified"},
            {"filename": "worker/test/a.test.ts", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+assert.equal(1, 1);"},
        ], {})
        self.assertIn("review_patch_unavailable", {f["rule"] for f in opaque})

    def test_python_snapshot_must_be_regular_bounded_base64_utf8_and_syntax_valid(self):
        source = b"value = 42\n"
        item = {"type": "file", "path": "scripts/a.py", "size": len(source),
                "encoding": "base64", "content": base64.b64encode(source).decode()}
        self.assertEqual(decode_python_content(item, "scripts/a.py"), "value = 42\n")
        with self.assertRaises(ReviewError):
            decode_python_content({**item, "type": "symlink"}, "scripts/a.py")
        with self.assertRaises(ReviewError):
            decode_python_content({**item, "size": 3}, "scripts/a.py")
        invalid = review_changed_files([
            {"filename": "scripts/a.py", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+if True print('bad')"},
            {"filename": "tests/test_a.py", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+assert True"},
        ], {"scripts/a.py": {"type": "file", "path": "scripts/a.py",
                             "size": len(b"if True print('bad')\n"), "encoding": "base64",
                             "content": base64.b64encode(b"if True print('bad')\n").decode()}})
        self.assertIn("python_static_parse", {f["rule"] for f in invalid})

    def test_rejects_nonregular_git_tree_entries_including_symlinks(self):
        regular = {"path": "scripts/a.py", "mode": "100644", "type": "blob", "sha": "a" * 40}
        self.assertEqual("a" * 40, validate_regular_git_blob_entry(regular, "scripts/a.py"))
        unsafe = (
            {**regular, "mode": "120000"}, {**regular, "type": "tree"},
            {**regular, "path": "other.py"}, {**regular, "sha": "not-a-sha"},
        )
        for entry in unsafe:
            with self.assertRaises(ReviewError):
                validate_regular_git_blob_entry(entry, "scripts/a.py")

    def test_workflow_and_trusted_reviewer_changes_require_separate_controlled_review(self):
        findings = review_changed_files([
            {"filename": ".github/workflows/android.yml", "status": "modified",
             "patch": "@@ -1 +1 @@\n-name: old\n+name: changed"},
            {"filename": "scripts/jarvis_trusted_pr_review.py", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+new"},
            {"filename": "scripts/jarvis_ci_strict_review.py", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+new"},
        ], {"scripts/jarvis_trusted_pr_review.py": {
            "type": "file", "path": "scripts/jarvis_trusted_pr_review.py",
            "size": len(b"value = 1\n"), "encoding": "base64",
            "content": base64.b64encode(b"value = 1\n").decode(),
        }, "scripts/jarvis_ci_strict_review.py": {
            "type": "file", "path": "scripts/jarvis_ci_strict_review.py",
            "size": len(b"value = 1\n"), "encoding": "base64",
            "content": base64.b64encode(b"value = 1\n").decode(),
        }})
        flagged = {(item["rule"], item["path"]) for item in findings}
        self.assertIn(("trusted_review_control_changed", ".github/workflows/android.yml"), flagged)
        self.assertIn(("trusted_review_control_changed", "scripts/jarvis_trusted_pr_review.py"), flagged)
        self.assertIn(("trusted_review_control_changed", "scripts/jarvis_ci_strict_review.py"), flagged)

    def test_removed_file_without_patch_is_not_silently_ignored(self):
        findings = review_changed_files([
            {"filename": "worker/src/deleted.ts", "status": "removed"},
            {"filename": "worker/test/deleted.test.ts", "status": "modified",
             "patch": "@@ -1 +1 @@\n-old\n+assert.equal(true, true);"},
        ], {})
        self.assertIn("review_patch_unavailable", {f["rule"] for f in findings})

    def test_patch_completeness_matches_github_addition_and_deletion_counts(self):
        validate_patch_completeness([{
            "filename": "worker/src/example.ts",
            "additions": 2,
            "deletions": 1,
            "patch": "@@ -1 +1,2 @@\n-old\n+new\n+second",
        }])

    def test_truncated_patch_is_rejected_when_hunk_counts_do_not_match(self):
        with self.assertRaisesRegex(ReviewError, "incomplete or inconsistent"):
            validate_patch_completeness([{
                "filename": "worker/src/example.ts",
                "additions": 2,
                "deletions": 1,
                "patch": "@@ -1 +1 @@\n-old\n+new",
            }])

    def test_patch_metadata_must_be_present_and_well_typed(self):
        invalid = (
            {"filename": "worker/src/example.ts", "deletions": 0, "patch": "@@ -0,0 +1 @@\n+x"},
            {"filename": "worker/src/example.ts", "additions": True, "deletions": 0, "patch": "@@ -0,0 +1 @@\n+x"},
            {"filename": "../escape.ts", "additions": 1, "deletions": 0, "patch": "@@ -0,0 +1 @@\n+x"},
        )
        for item in invalid:
            with self.subTest(item=item), self.assertRaises(ReviewError):
                validate_patch_completeness([item])

    def test_refuses_more_than_300_changed_files(self):
        findings = review_changed_files([{}] * 301, {})
        self.assertIn("changed_file_list_invalid", {f["rule"] for f in findings})


if __name__ == "__main__":
    unittest.main()
