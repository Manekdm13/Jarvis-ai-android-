import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.guest_disks import GuestDiskBuilder, GuestDiskError


class GuestDiskBuilderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.workspace = self.root / "workspace"
        self.attempt = self.root / "attempt"
        self.workspace.mkdir(mode=0o700)
        self.attempt.mkdir(mode=0o700)
        (self.workspace / "tests").mkdir()
        (self.workspace / "tests" / "test_one.py").write_text("assert True\n", encoding="utf-8")
        self.commands = []
        self.workspace_modes_during_mkfs = []

    def tearDown(self):
        self.temp.cleanup()

    def fake_runner(self, argv, **kwargs):
        self.commands.append((argv, kwargs))
        if argv[0].endswith("mke2fs"):
            self.workspace_modes_during_mkfs.append(self.workspace.stat().st_mode & 0o777)
            self.workspace_modes_during_mkfs.append((self.workspace / "tests").stat().st_mode & 0o777)
            Path(argv[-1]).write_bytes(b"mock ext4 image")

    def test_builds_bounded_workspace_and_jarvis_owned_output_disks(self):
        builder = GuestDiskBuilder(
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        result = builder.build(
            staged_workspace=str(self.workspace),
            attempt_directory=str(self.attempt),
        )
        self.assertTrue(Path(result.workspace_image).is_file())
        self.assertTrue(Path(result.output_image).is_file())
        self.assertEqual(self.workspace.stat().st_mode & 0o777, 0o700)
        self.assertEqual((self.workspace / "tests").stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.workspace_modes_during_mkfs, [0o755, 0o755, 0o755, 0o755])
        commands = [item[0] for item in self.commands]
        self.assertTrue(any("-d" in command and str(self.workspace) in command for command in commands))
        self.assertTrue(any("root_owner=10001:10001" in command for command in commands))
        self.assertEqual(Path(result.workspace_image).stat().st_mode & 0o777, 0o440)
        self.assertEqual(Path(result.output_image).stat().st_mode & 0o777, 0o440)

    def test_rejects_symlinked_workspace_files(self):
        (self.workspace / "link").symlink_to(self.workspace / "tests" / "test_one.py")
        builder = GuestDiskBuilder(
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        with self.assertRaises(GuestDiskError):
            builder.build(
                staged_workspace=str(self.workspace),
                attempt_directory=str(self.attempt),
            )
        self.assertEqual(self.commands, [])

    def test_rejects_non_private_attempt_directory(self):
        self.attempt.chmod(0o755)
        builder = GuestDiskBuilder(
            runner=self.fake_runner,
            expected_owner_uid=self.root.stat().st_uid,
        )
        with self.assertRaises(GuestDiskError):
            builder.build(
                staged_workspace=str(self.workspace),
                attempt_directory=str(self.attempt),
            )


if __name__ == "__main__":
    unittest.main()
