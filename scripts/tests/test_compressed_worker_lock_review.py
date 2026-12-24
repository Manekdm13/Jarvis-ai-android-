#!/usr/bin/env python3
"""Regression tests for the single reviewed compressed npm-lock exception."""
from __future__ import annotations
import gzip
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = SCRIPT_DIR.parent
sys.path.insert(0, str(SCRIPT_DIR))
from jarvis_ci_strict_review import StrictReviewError, verify_reviewed_compressed_lock


class CompressedWorkerLockReviewTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        (self.root / "worker").mkdir()
        shutil.copyfile(REPO_ROOT / "worker/package.json", self.root / "worker/package.json")
        shutil.copyfile(REPO_ROOT / "worker/package-lock.json.gz", self.root / "worker/package-lock.json.gz")

    def tearDown(self) -> None:
        self.temp.cleanup()

    def test_accepts_only_the_pinned_and_manifest_matched_lock_graph(self) -> None:
        result = verify_reviewed_compressed_lock(self.root, ["worker/package-lock.json.gz"])
        self.assertIn("109 npm package entries", result)
        self.assertIn("7ea72493d2bdb455577c0b0f412b63bd19b5e4f845584440ba422ef9ec9307d4", result)

    def test_rejects_a_modified_lock_even_when_valid_gzip_json(self) -> None:
        lock_path = self.root / "worker/package-lock.json.gz"
        raw = gzip.decompress(lock_path.read_bytes())
        parsed = json.loads(raw.decode("utf-8"))
        parsed["packages"][""]["devDependencies"]["wrangler"] = "4.177.1"
        lock_path.write_bytes(gzip.compress(json.dumps(parsed, separators=(",", ":")).encode("utf-8")))
        with self.assertRaises(StrictReviewError):
            verify_reviewed_compressed_lock(self.root, ["worker/package-lock.json.gz"])

    def test_rejects_oversized_decompressed_lock_with_a_bounded_read(self) -> None:
        lock_path = self.root / "worker/package-lock.json.gz"
        lock_path.write_bytes(gzip.compress(b"x" * (16 * 1024 * 1024 + 1)))
        with self.assertRaisesRegex(StrictReviewError, "decompressed-size limit"):
            verify_reviewed_compressed_lock(self.root, ["worker/package-lock.json.gz"])

    def test_does_not_apply_the_exception_when_the_lock_is_unchanged(self) -> None:
        self.assertIsNone(verify_reviewed_compressed_lock(self.root, ["worker/package.json"]))


if __name__ == "__main__":
    unittest.main()
