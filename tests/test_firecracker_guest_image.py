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
        python = root / "usr" / "bin" / "python3"
        node = root / "usr" / "bin" / "node"
        init.parent.mkdir(parents=True)
        agent.parent.mkdir(parents=True)
        python.parent.mkdir(parents=True)
        init.write_text("#!/bin/sh\\nexec /usr/lib/jarvis/guest-vsock-agent\\n")
        agent.write_text("#!/bin/sh\\nexit 0\\n")
        python.write_text("#!/bin/sh\\nexit 0\\n")
        node.write_text("#!/bin/sh\\nexit 0\\n")
        init.chmod(0o755)
        agent.chmod(0o755)
        python.chmod(0o755)
        node.chmod(0o755)
        modules = root / "usr" / "lib" / "jarvis" / "sandbox" / "firecracker_host"
        modules.mkdir(parents=True)
        for name in ("guest_agent.py", "vsock_transport.py", "guest_init.py"):
            (modules / name).write_text("# guest module fixture\\n")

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

    def test_tree_digest_requires_node_runtime(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "rootfs"
            root.mkdir(mode=0o700)
            self.make_rootfs(root)
            (root / "usr" / "bin" / "node").unlink()
            with self.assertRaises(GuestImageBuildError):
                rootfs_tree_digest(root)

    def test_kernel_hash_helper_reads_regular_file(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "kernel"
            path.write_bytes(b"kernel-image")
            self.assertEqual(hashlib.sha256(b"kernel-image").hexdigest(), _sha256_file(path))

    @unittest.skipUnless(os.geteuid() == 0 and Path("/usr/sbin/mke2fs").is_file(),
                         "Requires root and e2fsprogs for the image build integration test.")
    def test_build_creates_hash_pinned_read_only_ext4_image_pair(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            os.chmod(root, 0o700)
            kernel = root / "kernel"
            kernel.write_bytes(b"test-kernel-bytes-not-a-bootable-kernel")
            kernel.chmod(0o400)
            rootfs = root / "rootfs"
            rootfs.mkdir(mode=0o700)
            self.make_rootfs(rootfs)
            output = root / "out"
            output.mkdir(mode=0o700)
            kernel_hash = _sha256_file(kernel)
            tree_hash = rootfs_tree_digest(rootfs)
            manifest = build_images(
                kernel=kernel, rootfs=rootfs, output_dir=output,
                expected_kernel_sha256=kernel_hash,
                expected_rootfs_tree_sha256=tree_hash,
                image_size_mib=256,
            )
            kernel_image = output / manifest["kernel_image"]
            rootfs_image = output / manifest["rootfs_image"]
            self.assertEqual(0o400, kernel_image.stat().st_mode & 0o777)
            self.assertEqual(0o400, rootfs_image.stat().st_mode & 0o777)
            self.assertEqual(256 * 1024 * 1024, rootfs_image.stat().st_size)
            self.assertEqual(_sha256_file(rootfs_image),
                             manifest["rootfs_image_sha256"])
            self.assertFalse(manifest["execution_enabled"])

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
