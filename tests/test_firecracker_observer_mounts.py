import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sandbox.firecracker_host.independent_observer import IndependentTeardownObserver


class MountNamespaceObservationTests(unittest.TestCase):
    def make_observer(self, root, mountpoint):
        proc = root / "proc"
        pid = proc / "123"
        pid.mkdir(parents=True)
        (pid / "cmdline").write_bytes(b"")
        (pid / "cgroup").write_text("0::/\n", encoding="ascii")
        (pid / "mountinfo").write_text(
            "1 0 0:1 / / rw,relatime - ext4 /dev/root rw\n"
            + (f"2 1 0:2 / {mountpoint} rw,relatime - ext4 /dev/loop0 rw\n" if mountpoint else ""),
            encoding="utf-8",
        )
        cgroup = root / "cgroup"
        netns = root / "netns"
        cgroup.mkdir()
        netns.mkdir()
        observer = IndependentTeardownObserver(
            cgroup_parent=str(cgroup),
            netns_root=str(netns),
            proc_root=str(proc),
            jailer_root=str(root / "srv" / "jailer"),
            run=lambda *args, **kwargs: SimpleNamespace(returncode=1, stdout="", stderr='Device "jvtattempt" does not exist.'),
        )
        return observer

    def test_detects_mount_beneath_deleted_jail_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jail = root / "srv" / "jailer" / "attempt-123" / "root"
            mount = str(jail / "workspace")
            observer = self.make_observer(root, mount)
            evidence = observer.observe(
                attempt_id="attempt-123",
                netns_name="jv-attempt-123",
                tap_name="jvtattempt",
                cgroup_path=str(root / "cgroup" / "attempt-123"),
                jail_root=str(jail),
            expected_netns_inode=12345,
            )
            self.assertFalse(evidence.writable_mounts_absent)

    def test_checks_tap_inside_the_attempt_namespace_while_it_exists(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            netns_root = root / "netns"
            netns_root.mkdir()
            (netns_root / "jv-attempt-123").touch()
            proc = root / "proc"
            pid = proc / "123"
            pid.mkdir(parents=True)
            (pid / "cmdline").write_bytes(b"")
            (pid / "cgroup").write_text("0::/\n", encoding="ascii")
            (pid / "mountinfo").write_text("1 0 0:1 / / rw,relatime - ext4 /dev/root rw\n", encoding="utf-8")
            cgroup = root / "cgroup"
            cgroup.mkdir()
            calls = []
            observer = IndependentTeardownObserver(
                cgroup_parent=str(cgroup),
                netns_root=str(netns_root),
                proc_root=str(proc),
                jailer_root=str(root / "srv" / "jailer"),
                run=lambda argv, **kwargs: (calls.append(argv) or SimpleNamespace(returncode=0, stdout="2: jvtattempt: <BROADCAST>", stderr="")),
            )
            evidence = observer.observe(
                attempt_id="attempt-123",
                netns_name="jv-attempt-123",
                tap_name="jvtattempt",
                cgroup_path=str(cgroup / "attempt-123"),
                jail_root=str(root / "srv" / "jailer" / "attempt-123" / "root"),
            expected_netns_inode=12345,
            )
            self.assertEqual([], calls, "an existing namespace already proves teardown is incomplete")
            self.assertFalse(evidence.tap_device_removed)

    def test_unknown_ip_failure_does_not_prove_tap_absence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            observer = self.make_observer(root, None)
            observer.run = lambda *args, **kwargs: SimpleNamespace(returncode=127, stdout="", stderr="ip: permission denied")
            with self.assertRaisesRegex(Exception, "TAP absence could not be proven"):
                observer.observe(
                    attempt_id="attempt-123",
                    netns_name="jv-attempt-123",
                    tap_name="jvtattempt",
                    cgroup_path=str(root / "cgroup" / "attempt-123"),
                    jail_root=str(root / "srv" / "jailer" / "attempt-123" / "root"),
                expected_netns_inode=12345,
                )

    def test_rejects_jail_root_outside_configured_attempt_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            observer = self.make_observer(root, None)
            with self.assertRaisesRegex(Exception, "Jail root does not match"):
                observer.observe(
                    attempt_id="attempt-123",
                    netns_name="jv-attempt-123",
                    tap_name="jvtattempt",
                    cgroup_path=str(root / "cgroup" / "attempt-123"),
                    jail_root=str(root / "untrusted" / "root"),
                    expected_netns_inode=12345,
                )

    def test_rejects_symlinked_attempt_jail_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jailer = root / "srv" / "jailer"
            jailer.mkdir(parents=True)
            outside = root / "outside"
            outside.mkdir()
            (jailer / "attempt-123").symlink_to(outside, target_is_directory=True)
            observer = self.make_observer(root, None)
            with self.assertRaisesRegex(Exception, "symbolic link"):
                observer.observe(
                    attempt_id="attempt-123",
                    netns_name="jv-attempt-123",
                    tap_name="jvtattempt",
                    cgroup_path=str(root / "cgroup" / "attempt-123"),
                    jail_root=str(jailer / "attempt-123" / "root"),
                    expected_netns_inode=12345,
                )

    def test_accepts_absence_of_jail_mounts_in_visible_namespaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jail = root / "srv" / "jailer" / "attempt-123" / "root"
            observer = self.make_observer(root, None)
            evidence = observer.observe(
                attempt_id="attempt-123",
                netns_name="jv-attempt-123",
                tap_name="jvtattempt",
                cgroup_path=str(root / "cgroup" / "attempt-123"),
                jail_root=str(jail),
            expected_netns_inode=12345,
            )
            self.assertTrue(evidence.writable_mounts_absent)


if __name__ == "__main__":
    unittest.main()
