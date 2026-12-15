import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from sandbox.firecracker_host.protocol import workspace_manifest_digest
from sandbox.firecracker_host.staging import StagingError, stage_workspace


class FirecrackerStagingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.base = Path(self.temp.name)
        self.destination = self.base / "private-attempt"
        self.destination.mkdir(mode=0o700)
        os.chmod(self.destination, 0o700)
        self.content = b"export const safe = true;"

    def manifest(self):
        value = {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "task_id": "task-source",
            "approval_scope_digest": "a" * 64,
            "fencing_token": "b" * 64,
            "files": [{
                "path": "worker/src/safe.ts",
                "size": len(self.content),
                "sha256": hashlib.sha256(self.content).hexdigest(),
                "mode": 0o644,
            }],
        }
        value["workspace_digest"] = workspace_manifest_digest(value)
        return value

    def stage(self, manifest=None, payloads=None, destination=None):
        return stage_workspace(
            self.manifest() if manifest is None else manifest,
            {"worker/src/safe.ts": self.content} if payloads is None else payloads,
            self.destination if destination is None else destination,
            expected_attempt_id="attempt-123",
            expected_task_id="task-source",
            expected_approval_scope_digest="a" * 64,
            expected_fencing_token="b" * 64,
            allowed_paths=["worker/src"],
            expected_owner_uid=os.geteuid(),
        )

    def test_stages_only_verified_manifest_files(self):
        result = self.stage()
        target = self.destination / "worker/src/safe.ts"
        self.assertEqual(["worker/src/safe.ts"], result["staged_paths"])
        self.assertEqual(self.content, target.read_bytes())
        self.assertEqual(0o644, target.stat().st_mode & 0o777)

    def test_payload_set_must_match_manifest_exactly(self):
        with self.assertRaises(StagingError):
            self.stage(payloads={})
        with self.assertRaises(StagingError):
            self.stage(payloads={"worker/src/safe.ts": self.content, "extra": b"x"})

    def test_payload_size_and_digest_are_verified_before_write(self):
        with self.assertRaises(StagingError):
            self.stage(payloads={"worker/src/safe.ts": b"tampered"})
        self.assertEqual([], list(self.destination.iterdir()))

    def test_existing_target_is_never_overwritten(self):
        parent = self.destination / "worker/src"
        parent.mkdir(parents=True)
        target = parent / "safe.ts"
        target.write_bytes(b"attacker")
        with self.assertRaises(StagingError):
            self.stage()
        self.assertEqual(b"attacker", target.read_bytes())

    def test_symlinked_parent_is_never_followed(self):
        outside = self.base / "outside"
        outside.mkdir()
        (self.destination / "worker").symlink_to(outside, target_is_directory=True)
        with self.assertRaises(StagingError):
            self.stage()
        self.assertEqual([], list(outside.iterdir()))

    def test_symlinked_staging_root_is_rejected(self):
        real = self.base / "real-root"
        real.mkdir(mode=0o700)
        alias = self.base / "root-link"
        alias.symlink_to(real, target_is_directory=True)
        with self.assertRaises(StagingError):
            self.stage(destination=alias)

    def test_symlinked_ancestor_of_staging_root_is_rejected(self):
        alias_parent = self.base / "parent-link"
        alias_parent.symlink_to(self.base, target_is_directory=True)
        with self.assertRaises(StagingError):
            self.stage(destination=alias_parent / "private-attempt")

    def test_non_private_staging_root_is_rejected(self):
        os.chmod(self.destination, 0o755)
        with self.assertRaises(StagingError):
            self.stage()

    def test_nonempty_staging_root_is_rejected(self):
        (self.destination / "unexpected").write_text("not from manifest")
        with self.assertRaises(StagingError):
            self.stage()


if __name__ == "__main__":
    unittest.main()
