import hashlib
import os
from pathlib import Path
import tempfile
import unittest

from sandbox.firecracker_host.build_guest_image import (
    GuestImageBuildError, _sha256_file, build_images, rootfs_tree_digest,
)


class ImmutableGuestImageTests(unittest.TestCase):
    def make_rootfs(self, root):
        init = root / "sbin" / "init"
        agent = root / "usr" / "lib" / "jarvis" / "guest-vsock-agent"
        init.parent.mkdir(parents=True)
        agent.parent.mkdir(parents=True)
        init.write_text("#!/bin/sh\nexec /usr/lib/jarvis/guest-vsock-agent\n")
        agent.write_text("#!/bin/sh\nexit 0\n")
        init.chmod(0o755)
        agent.chmod(0o755)

    def test_tree_digest_is_deterministic_and_content_sensitive(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rootfs"
            root.mkdir(mode=0o700)
            self.make_rootfs(root)
            first = rootfs_tree_digest(root)
            self.assertEqual(first, rootfs_tree_digest(root))
            (root / "etc").mkdir()
            (root / "etc" / "release").write_text("guest-v1")
            self.assertNotEqual(first, rootfs_tree_digest(root))

    def test_symlink_and_private_key_inputs_are_rejected(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rootfs"
            root.mkdir(mode=0o700)
            self.make_rootfs(root)
            (root / "etc").mkdir()
            (root / "etc" / "host.key").write_text("not-a-key")
            with self.assertRaises(GuestImageBuildError):
                rootfs_tree_digest(root)
            (root / "etc" / "host.key").unlink()
            (root / "escape").symlink_to("/etc/passwd")
            with self.assertRaises(GuestImageBuildError):
                rootfs_tree_digest(root)

    def test_kernel_hash_helper_reads_regular_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "kernel"
            path.write_bytes(b"kernel-image")
            self.assertEqual(hashlib.sha256(b"kernel-image").hexdigest(), _sha256_file(path))

    def test_build_requires_controlled_root_environment(self):
        if os.geteuid() == 0:
            self.skipTest("This check is specifically for an unprivileged CI runner.")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            kernel = root / "kernel"
            kernel.write_bytes(b"kernel")
            rootfs = root / "rootfs"
            rootfs.mkdir(mode=0o700)
            output = root / "out"
            output.mkdir(mode=0o700)
            with self.assertRaises(GuestImageBuildError):
                build_images(
                    kernel=kernel, rootfs=rootfs, output_dir=output,
                    expected_kernel_sha256="0" * 64,
                    expected_rootfs_tree_sha256="0" * 64,
                    image_size_mib=512,
                )


if __name__ == "__main__":
    unittest.main()
