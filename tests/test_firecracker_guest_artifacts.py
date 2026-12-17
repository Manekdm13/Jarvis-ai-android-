import hashlib
import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.guest_artifacts import (
    GuestArtifactError,
    verify_guest_artifacts,
)


class GuestArtifactManifestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.kernel = self.root / "vmlinux"
        self.initrd = self.root / "initrd.img"
        self.rootfs = self.root / "rootfs.ext4"
        self.manifest = self.root / "SHA256SUMS"
        self.kernel.write_bytes(b"pinned kernel bytes")
        self.initrd.write_bytes(b"pinned initramfs bytes")
        self.rootfs.write_bytes(b"pinned root filesystem bytes")
        self._write_manifest()

    def tearDown(self):
        self.temp.cleanup()

    def _write_manifest(self):
        entries = [
            (hashlib.sha256(self.kernel.read_bytes()).hexdigest(), "vmlinux"),
            (hashlib.sha256(self.initrd.read_bytes()).hexdigest(), "initrd.img"),
            (hashlib.sha256(self.rootfs.read_bytes()).hexdigest(), "rootfs.ext4"),
        ]
        self.manifest.write_text(
            "".join(digest + "  " + name + "\n" for digest, name in entries),
            encoding="ascii",
        )

    def test_accepts_exact_kernel_and_rootfs_manifest(self):
        result = verify_guest_artifacts(
            kernel_path=self.kernel,
            rootfs_path=self.rootfs,
            initrd_path=self.initrd,
            manifest_path=self.manifest,
        )
        self.assertEqual(set(result), {"vmlinux", "initrd.img", "rootfs.ext4"})

    def test_rejects_kernel_or_rootfs_tampering(self):
        self.kernel.write_bytes(b"tampered kernel")
        with self.assertRaises(GuestArtifactError):
            verify_guest_artifacts(
                kernel_path=self.kernel,
                rootfs_path=self.rootfs,
                initrd_path=self.initrd,
                manifest_path=self.manifest,
            )

    def test_rejects_duplicate_or_extra_manifest_entries(self):
        raw = self.manifest.read_text(encoding="ascii")
        self.manifest.write_text(raw + raw.splitlines()[0] + "\n", encoding="ascii")
        with self.assertRaises(GuestArtifactError):
            verify_guest_artifacts(
                kernel_path=self.kernel,
                rootfs_path=self.rootfs,
                initrd_path=self.initrd,
                manifest_path=self.manifest,
            )

    def test_rejects_symlinked_artifact(self):
        link = self.root / "kernel-link"
        link.symlink_to(self.kernel)
        with self.assertRaises(GuestArtifactError):
            verify_guest_artifacts(
                kernel_path=link,
                rootfs_path=self.rootfs,
                initrd_path=self.initrd,
                manifest_path=self.manifest,
            )


if __name__ == "__main__":
    unittest.main()
