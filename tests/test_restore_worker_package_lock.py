import gzip
import hashlib
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "restore_worker_package_lock", ROOT / "scripts" / "restore_worker_package_lock.py"
)
restore = importlib.util.module_from_spec(SPEC)
assert SPEC and SPEC.loader
SPEC.loader.exec_module(restore)


class RestoreWorkerPackageLockTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.worker = self.root / "worker"
        self.worker.mkdir()
        self.archive = self.worker / "package-lock.json.gz"
        self.output = self.worker / "package-lock.json"
        self.package = {
            "name": "jarvis-ai-gateway",
            "dependencies": {"example-dependency": "^1.2.3"},
            "devDependencies": {"typescript": "^5.9.3"},
        }
        self.lock = {
            "name": "jarvis-ai-gateway",
            "lockfileVersion": 3,
            "packages": {
                "": {
                    "name": "jarvis-ai-gateway",
                    "dependencies": {"example-dependency": "^1.2.3"},
                    "devDependencies": {"typescript": "^5.9.3"},
                },
                "node_modules/example-dependency": {
                    "version": "1.2.4",
                    "resolved": "https://registry.npmjs.org/example-dependency/-/example-dependency-1.2.4.tgz",
                    "integrity": "sha512-ZXhhbXBsZQ==",
                },
            },
        }
        self.write_package()
        self.write_archive()

    def write_package(self):
        (self.worker / "package.json").write_text(
            json.dumps(self.package), encoding="utf-8"
        )

    def write_archive(self):
        raw = json.dumps(self.lock, separators=(",", ":")).encode("utf-8")
        archive = gzip.compress(raw, mtime=0)
        self.archive.write_bytes(archive)
        self.archive_sha = hashlib.sha256(archive).hexdigest()
        self.lock_sha = hashlib.sha256(raw).hexdigest()

    def call_restore(self):
        with patch.object(restore, "ROOT", self.root), \
             patch.object(restore, "WORKER", self.worker), \
             patch.object(restore, "ARCHIVE", self.archive), \
             patch.object(restore, "OUTPUT", self.output), \
             patch.object(restore, "EXPECTED_ARCHIVE_SHA256", self.archive_sha), \
             patch.object(restore, "EXPECTED_LOCK_SHA256", self.lock_sha):
            restore.main()

    def test_restores_exact_lockfile_after_all_integrity_checks(self):
        self.call_restore()
        restored = self.output.read_bytes()
        self.assertEqual(self.lock_sha, hashlib.sha256(restored).hexdigest())
        self.assertEqual(self.lock, json.loads(restored))

    def test_rejects_modified_archive_before_writing_output(self):
        self.archive.write_bytes(self.archive.read_bytes() + b"tamper")
        with self.assertRaises(SystemExit):
            self.call_restore()
        self.assertFalse(self.output.exists())

    def test_rejects_dependency_declaration_mismatch(self):
        self.lock["packages"][""]["dependencies"]["example-dependency"] = "^9.0.0"
        self.write_archive()
        with self.assertRaises(SystemExit):
            self.call_restore()
        self.assertFalse(self.output.exists())

    def test_rejects_non_registry_package_sources(self):
        self.lock["packages"]["node_modules/example-dependency"]["resolved"] = (
            "http://attacker.invalid/example-dependency.tgz"
        )
        self.write_archive()
        with self.assertRaises(SystemExit):
            self.call_restore()
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
