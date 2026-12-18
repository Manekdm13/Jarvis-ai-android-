import unittest

from sandbox.firecracker_host.guest_daemon import _identity_from_kernel_cmdline
from sandbox.firecracker_host.guest_init import GuestInitError
from sandbox.firecracker_host.guest_runtime import (
    MAX_OUTPUT_BYTES, PROFILES, _mount_fields, verify_guest_confinement,
)


STATUS = """Name: python3
Uid: 1001 1001 1001 1001
Gid: 1001 1001 1001 1001
NoNewPrivs: 1
Seccomp: 2
CapEff: 0000000000000000
"""
MOUNTS = """36 25 0:32 / /workspace ro,nosuid,nodev,noexec,relatime - ext4 /dev/vda ro
37 25 0:33 / /output rw,nosuid,nodev,noexec,relatime - ext4 /dev/vdb rw
38 25 0:34 / /run/jarvis/credentials ro,nosuid,nodev,noexec,relatime - ext4 /dev/vdd ro
"""


class GuestRuntimeTests(unittest.TestCase):
    def test_reads_all_four_uid_and_gid_values_from_proc_status(self):
        verify_guest_confinement(status_text=STATUS, mountinfo_text=MOUNTS)

    def test_rejects_root_filesystem_uid_or_gid_from_proc_status(self):
        for bad_status in (
            STATUS.replace("Uid: 1001 1001 1001 1001", "Uid: 1001 1001 1001 0"),
            STATUS.replace("Gid: 1001 1001 1001 1001", "Gid: 1001 1001 1001 0"),
        ):
            with self.subTest(status=bad_status):
                with self.assertRaises(GuestInitError):
                    verify_guest_confinement(status_text=bad_status, mountinfo_text=MOUNTS)

    def test_accepts_only_fully_confined_non_root_service(self):
        verify_guest_confinement(
            status_text=STATUS, mountinfo_text=MOUNTS,
            uid_values=(1001, 1001, 1001, 1001),
            gid_values=(1001, 1001, 1001, 1001),
        )

    def test_rejects_missing_no_new_privileges_or_seccomp(self):
        for bad_status in (
            STATUS.replace("NoNewPrivs: 1", "NoNewPrivs: 0"),
            STATUS.replace("Seccomp: 2", "Seccomp: 0"),
            STATUS.replace("CapEff: 0000000000000000", "CapEff: 0000000000000001"),
        ):
            with self.subTest(status=bad_status):
                with self.assertRaises(GuestInitError):
                    verify_guest_confinement(
                        status_text=bad_status, mountinfo_text=MOUNTS,
                        uid_values=(1001, 1001, 1001, 1001),
                    )

    def test_rejects_root_identity_and_writable_workspace(self):
        with self.assertRaises(GuestInitError):
            verify_guest_confinement(
                status_text=STATUS, mountinfo_text=MOUNTS,
                uid_values=(0, 0, 0, 0),
            )
        with self.assertRaises(GuestInitError):
            verify_guest_confinement(
                status_text=STATUS,
                mountinfo_text=MOUNTS.replace("/workspace ro,", "/workspace rw,"),
                uid_values=(1001, 1001, 1001, 1001),
            )

    def test_ignores_duplicate_unrelated_mountpoints_but_rejects_ambiguous_boundary_mounts(self):
        unrelated_duplicate = (
            MOUNTS
            + "38 25 0:35 / /tmp rw,nosuid,nodev - tmpfs tmpfs rw\n"
            + "39 25 0:36 / /tmp rw,nosuid,nodev - tmpfs tmpfs rw\n"
        )
        verify_guest_confinement(
            status_text=STATUS, mountinfo_text=unrelated_duplicate,
            uid_values=(1001, 1001, 1001, 1001),
        )
        for duplicate in (
            "38 25 0:35 / /workspace rw,nosuid,nodev,noexec - ext4 /dev/vdd rw\n",
            "38 25 0:35 / /output ro,nosuid,nodev,noexec - ext4 /dev/vdd ro\n",
            "38 25 0:35 / /run/jarvis/credentials rw,nosuid,nodev,noexec - ext4 /dev/vde rw\n",
        ):
            with self.subTest(duplicate=duplicate):
                with self.assertRaisesRegex(GuestInitError, "ambiguous"):
                    verify_guest_confinement(
                        status_text=STATUS, mountinfo_text=MOUNTS + duplicate,
                        uid_values=(1001, 1001, 1001, 1001),
                    )

    def test_rejects_root_group_even_when_uid_is_unprivileged(self):
        with self.assertRaises(GuestInitError):
            verify_guest_confinement(
                status_text=STATUS, mountinfo_text=MOUNTS,
                uid_values=(1001, 1001, 1001, 1001),
                gid_values=(0, 0, 0, 0),
            )

    def test_credentials_mount_must_be_read_only_and_non_executable(self):
        with self.assertRaises(GuestInitError):
            verify_guest_confinement(
                status_text=STATUS,
                mountinfo_text=MOUNTS.replace("/run/jarvis/credentials ro,", "/run/jarvis/credentials rw,"),
                uid_values=(1001, 1001, 1001, 1001),
            )

    def test_output_mount_must_be_writable(self):
        with self.assertRaises(GuestInitError):
            verify_guest_confinement(
                status_text=STATUS,
                mountinfo_text=MOUNTS.replace("/output rw,", "/output ro,"),
                uid_values=(1001, 1001, 1001, 1001),
            )

    def test_mountinfo_octal_escapes_are_decoded(self):
        mountpoint, options = _mount_fields(
            "38 25 0:34 / /workspace\\040data ro,relatime - ext4 /dev/vdc ro"
        )
        self.assertEqual(mountpoint, "/workspace data")
        self.assertIn("ro", options)

    def test_kernel_cmdline_binds_attempt_and_workspace(self):
        attempt, digest = _identity_from_kernel_cmdline(
            "console=ttyS0 jarvis.attempt_id=attempt-123 "
            + "jarvis.workspace_digest=" + "a" * 64
        )
        self.assertEqual(attempt, "attempt-123")
        self.assertEqual(digest, "a" * 64)

    def test_kernel_cmdline_rejects_duplicate_or_missing_identity(self):
        with self.assertRaises(GuestInitError):
            _identity_from_kernel_cmdline(
                "jarvis.attempt_id=attempt-1 jarvis.attempt_id=attempt-2 "
                + "jarvis.workspace_digest=" + "a" * 64
            )
        with self.assertRaises(GuestInitError):
            _identity_from_kernel_cmdline("console=ttyS0")

    def test_profiles_are_fixed_argv_without_shell_or_request_paths(self):
        self.assertEqual(set(PROFILES), {"python-tests", "python-compile", "worker-specialists"})
        for profile, argv in PROFILES.items():
            self.assertIsInstance(argv, tuple)
            self.assertTrue(argv[0].startswith("/usr/bin/"))
            self.assertNotIn("/bin/sh", argv)
            self.assertNotIn("/bin/bash", argv)
            if profile.startswith("python-"):
                self.assertIn("-c", argv)
                self.assertIn("pycache_prefix=/tmp/pycache", argv)
            else:
                self.assertNotIn("-c", argv)
        self.assertIn("compileall.compile_dir", " ".join(PROFILES["python-compile"]))
        worker_argv = PROFILES["worker-specialists"]
        self.assertEqual(worker_argv, ("/usr/bin/node", "--jitless", "--no-expose-wasm", "--test", "worker/test/specialist_execution.integration.test.mjs"))
        self.assertNotIn("--experimental-strip-types", worker_argv)
        self.assertIn("--no-expose-wasm", worker_argv)
        self.assertEqual(MAX_OUTPUT_BYTES, 64 * 1024)


if __name__ == "__main__":
    unittest.main()
