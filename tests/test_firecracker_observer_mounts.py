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
        (pid / "task").mkdir()
        (pid / "cmdline").write_bytes(b"")
        (pid / "cgroup").write_text("0::/\n", encoding="ascii")
        (pid / "ns").mkdir()
        (pid / "ns" / "net").symlink_to("net:[999]")
        (pid / "ns" / "mnt").symlink_to("mnt:[999]")
        (pid / "fd").mkdir()
        (pid / "net").mkdir()
        (pid / "net" / "dev").write_text(
            "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n",
            encoding="ascii",
        )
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
            observer_id="jarvis-host-observer-test0001",
            cgroup_parent=str(cgroup),
            netns_root=str(netns),
            proc_root=str(proc),
            run=lambda *args, **kwargs: SimpleNamespace(returncode=1),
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
                netns_inode=888,
                mount_namespace_inode=777,
                tap_name="jvtattempt",
                cgroup_path=str(root / "cgroup" / "attempt-123"),
                jail_root=str(jail),
                vm_pid=456,
                vm_start_time_ticks=777,
            )
            self.assertFalse(evidence.writable_mounts_absent)

    def test_unescapes_mountinfo_paths_before_jail_prefix_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jail = root / "srv" / "jailer" / "attempt space" / "root"
            escaped_mount = str(jail / "workspace").replace(" ", r"\040")
            observer = self.make_observer(root, escaped_mount)
            evidence = observer.observe(
                attempt_id="attempt-123",
                netns_name="jv-attempt-123",
                netns_inode=888,
                mount_namespace_inode=777,
                tap_name="jvtattempt",
                cgroup_path=str(root / "cgroup" / "attempt-123"),
                jail_root=str(jail),
                vm_pid=456,
                vm_start_time_ticks=777,
            )
            self.assertFalse(evidence.writable_mounts_absent)

    def test_accepts_absence_of_jail_mounts_in_visible_namespaces(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            jail = root / "srv" / "jailer" / "attempt-123" / "root"
            observer = self.make_observer(root, None)
            evidence = observer.observe(
                attempt_id="attempt-123",
                netns_name="jv-attempt-123",
                netns_inode=888,
                mount_namespace_inode=777,
                tap_name="jvtattempt",
                cgroup_path=str(root / "cgroup" / "attempt-123"),
                jail_root=str(jail),
                vm_pid=456,
                vm_start_time_ticks=777,
            )
            self.assertTrue(evidence.writable_mounts_absent)
            self.assertEqual(observer.observer_id, evidence.observer_id)


if __name__ == "__main__":
    unittest.main()
