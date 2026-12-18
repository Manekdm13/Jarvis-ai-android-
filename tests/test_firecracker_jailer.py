import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.jailer import (
    JailerConfig, JailerError, JailerProcess, require_root_owned_path_chain,
)


def config(**overrides):
    values = {
        "jailer_path": "/usr/bin/jailer",
        "firecracker_path": "/usr/bin/firecracker",
        "chroot_base": "/srv/jailer",
        "cgroup_parent": "/sys/fs/cgroup/jarvis.slice",
        "cgroup_root": "/sys/fs/cgroup",
        "netns_root": "/run/netns",
        "netns_name": "jv-attempt-123",
        "uid": 1001,
        "gid": 1001,
        "kernel_image": "/opt/jarvis/kernel",
        "initrd_image": "/opt/jarvis/initrd.img",
        "rootfs_image": "/opt/jarvis/rootfs.ext4",
        "image_manifest": "/opt/jarvis/SHA256SUMS",
        "workspace_image": "/opt/jarvis/workspace.ext4",
        "output_image": "/opt/jarvis/output.ext4",
        "credentials_image": "/opt/jarvis/credentials.ext4",
        "vcpu_count": 2,
        "memory_mib": 1024,
        "boot_args": "console=ttyS0 root=/dev/vda ro reboot=k panic=1",
    }
    values.update(overrides)
    return JailerConfig(**values)


class FirecrackerJailerArgTests(unittest.TestCase):
    def test_jailer_input_parent_chain_rejects_symlinked_ancestor(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            actual = root / "actual"
            actual.mkdir()
            alias = root / "alias"
            alias.symlink_to(actual, target_is_directory=True)
            with self.assertRaisesRegex(JailerError, "root-owned directory"):
                require_root_owned_path_chain(alias)

    def test_jailer_input_parent_chain_rejects_untrusted_owner(self):
        with tempfile.TemporaryDirectory() as temp:
            with self.assertRaisesRegex(JailerError, "root-owned directory"):
                require_root_owned_path_chain(Path(temp))

    def test_chroot_path_matches_firecracker_jailer_layout(self):
        process = JailerProcess(config())
        paths = process.paths_for_attempt("attempt-123")

        self.assertEqual(
            paths["jail_root"],
            "/srv/jailer/firecracker/attempt-123/root",
        )
        self.assertEqual(
            paths["api_socket"],
            "/srv/jailer/firecracker/attempt-123/root/firecracker.socket",
        )

    def test_argv_uses_existing_cgroup_and_absolute_netns_handle(self):
        process = JailerProcess(config())
        argv = process.build_argv("attempt-123")

        self.assertIn("--cgroup-version", argv)
        self.assertEqual(argv[argv.index("--cgroup-version") + 1], "2")
        self.assertEqual(argv[argv.index("--parent-cgroup") + 1], "jarvis.slice/attempt-123")
        self.assertEqual(argv[argv.index("--netns") + 1], "/run/netns/jv-attempt-123")
        self.assertEqual(argv[-2:], ["--api-sock", "firecracker.socket"])
        self.assertNotIn("--cgroup", argv)

    def test_attempt_cgroup_outside_unified_mount_is_rejected(self):
        process = JailerProcess(config(cgroup_parent="/var/lib/jarvis/cgroups"))
        with self.assertRaisesRegex(JailerError, "outside the unified cgroup mount"):
            process.paths_for_attempt("attempt-123")

    def test_captures_kernel_process_start_time_even_when_comm_contains_parentheses(self):
        with tempfile.TemporaryDirectory() as temp:
            proc_root = Path(temp)
            process_dir = proc_root / "4242"
            process_dir.mkdir()
            fields = ["0"] * 18 + ["777"]
            (process_dir / "stat").write_text(
                "4242 (firecracker (jailer)) S " + " ".join(fields),
                encoding="ascii",
            )
            process = JailerProcess(config(), proc_root=str(proc_root))
            self.assertEqual(777, process._process_start_time_ticks(4242))

    def test_captures_unique_mount_namespace_inode_from_proc_handle(self):
        with tempfile.TemporaryDirectory() as temp:
            proc_root = Path(temp)
            process_dir = proc_root / "4242"
            namespace_dir = process_dir / "ns"
            namespace_dir.mkdir(parents=True)
            (namespace_dir / "mnt").symlink_to("mnt:[4026532999]")
            process = JailerProcess(config(), proc_root=str(proc_root))
            self.assertEqual(4026532999, process._process_namespace_inode(4242, "mnt"))

    def test_rejects_malformed_mount_namespace_handle(self):
        with tempfile.TemporaryDirectory() as temp:
            proc_root = Path(temp)
            namespace_dir = proc_root / "4242" / "ns"
            namespace_dir.mkdir(parents=True)
            (namespace_dir / "mnt").symlink_to("net:[4026532999]")
            process = JailerProcess(config(), proc_root=str(proc_root))
            with self.assertRaisesRegex(JailerError, "namespace handle is malformed"):
                process._process_namespace_inode(4242, "mnt")

    def test_rejects_malformed_or_missing_kernel_process_identity(self):
        with tempfile.TemporaryDirectory() as temp:
            proc_root = Path(temp)
            process_dir = proc_root / "4242"
            process_dir.mkdir()
            (process_dir / "stat").write_text("malformed", encoding="ascii")
            process = JailerProcess(config(), proc_root=str(proc_root))
            with self.assertRaisesRegex(JailerError, "malformed"):
                process._process_start_time_ticks(4242)
            with self.assertRaisesRegex(JailerError, "start-time identity"):
                process._process_start_time_ticks(9999)

    def test_invalid_attempt_identity_is_rejected_before_path_construction(self):
        process = JailerProcess(config())
        with self.assertRaises(JailerError):
            process.build_argv("../escape")


if __name__ == "__main__":
    unittest.main()
