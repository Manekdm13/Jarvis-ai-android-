from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from sandbox.firecracker_host.independent_observer import (
    IndependentTeardownObserver, ObservationError,
)


class IndependentObserverMountTests(unittest.TestCase):
    def make_observer(self, root, mountinfo):
        proc = root / "proc"
        process = proc / "123"
        process.mkdir(parents=True)
        (process / "task").mkdir()
        (process / "cmdline").write_bytes(b"sleep\x00")
        (process / "cgroup").write_text("0::/user.slice\n")
        (process / "ns").mkdir()
        (process / "ns" / "net").symlink_to("net:[999]")
        (process / "ns" / "mnt").symlink_to("mnt:[999]")
        (process / "fd").mkdir()
        (process / "net").mkdir()
        (process / "net" / "dev").write_text(
            "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n",
            encoding="ascii",
        )
        if mountinfo is not None:
            (process / "mountinfo").write_text(mountinfo)
        cgroups = root / "cgroups"
        cgroups.mkdir()
        netns = root / "netns"
        netns.mkdir()
        observer = IndependentTeardownObserver(
            observer_id="jarvis-host-observer-test0001",
            cgroup_parent=str(cgroups),
            netns_root=str(netns),
            proc_root=str(proc),
            run=lambda *args, **kwargs: SimpleNamespace(returncode=1),
        )
        return observer

    def observe(self, observer, *, vm_pid=456, vm_start_time_ticks=777):
        return observer.observe(
            attempt_id="attempt-1",
            netns_name="jarvis-attempt-1",
            netns_inode=888,
            mount_namespace_inode=777,
            tap_name="tapjarvis1",
            cgroup_path=str(observer.cgroup_parent / "attempt-1"),
            jail_root="/var/lib/jarvis/jail/attempt-1/root",
            vm_pid=vm_pid,
            vm_start_time_ticks=vm_start_time_ticks,
        )

    def test_remaining_mount_under_jail_root_blocks_teardown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(
                root,
                "36 25 0:32 / /var/lib/jarvis/jail/attempt-1/root rw,relatime - ext4 /dev/root rw\n",
            )
            evidence = self.observe(observer)
            self.assertFalse(evidence.writable_mounts_absent)

    def test_no_remaining_jail_mount_can_be_observed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(
                root,
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n",
            )
            evidence = self.observe(observer)
            self.assertTrue(evidence.writable_mounts_absent)
            self.assertEqual(observer.observer_id, evidence.observer_id)

    def test_live_pinned_vm_pid_blocks_teardown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n")
            process = root / "proc" / "456"
            process.mkdir()
            (process / "task").mkdir()
            (process / "cmdline").write_bytes(b"unrelated\x00process\x00")
            (process / "ns").mkdir()
            (process / "ns" / "net").symlink_to("net:[999]")
            (process / "ns" / "mnt").symlink_to("mnt:[999]")
            (process / "fd").mkdir()
            (process / "net").mkdir()
            (process / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n",
                encoding="ascii",
            )
            (process / "cgroup").write_text("0::/user.slice\n", encoding="ascii")
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n",
                encoding="utf-8",
            )
            fields = ["0"] * 18 + ["777"]
            (process / "stat").write_text(
                "456 (firecracker (jailer)) S " + " ".join(fields),
                encoding="ascii",
            )
            evidence = self.observe(observer, vm_pid=456, vm_start_time_ticks=777)
            self.assertFalse(evidence.vm_process_absent)

    def test_reused_pid_with_different_start_time_is_not_the_original_vm(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n")
            process = root / "proc" / "456"
            process.mkdir()
            (process / "task").mkdir()
            (process / "cmdline").write_bytes(b"unrelated\x00process\x00")
            (process / "ns").mkdir()
            (process / "ns" / "net").symlink_to("net:[999]")
            (process / "ns" / "mnt").symlink_to("mnt:[999]")
            (process / "fd").mkdir()
            (process / "net").mkdir()
            (process / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\n face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n",
                encoding="ascii",
            )
            (process / "cgroup").write_text("0::/user.slice\n", encoding="ascii")
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n",
                encoding="utf-8",
            )
            fields = ["0"] * 18 + ["999"]
            (process / "stat").write_text(
                "456 (unrelated process) S " + " ".join(fields),
                encoding="ascii",
            )
            evidence = self.observe(observer, vm_pid=456, vm_start_time_ticks=777)
            self.assertTrue(evidence.vm_process_absent)

    def test_open_namespace_fd_blocks_teardown_after_named_handle_is_removed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n")
            process = root / "proc" / "456"
            process.mkdir()
            (process / "task").mkdir()
            (process / "cmdline").write_bytes(b"unrelated")
            (process / "cgroup").write_text("0::/user.slice")
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n"
            )
            (process / "ns").mkdir()
            (process / "ns" / "net").symlink_to("net:[999]")
            (process / "ns" / "mnt").symlink_to("mnt:[999]")
            (process / "fd").mkdir()
            (process / "fd" / "9").symlink_to("net:[888]")
            (process / "fd" / "10").symlink_to("mnt:[777]")
            (process / "net").mkdir()
            (process / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\n"
                " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n"
            )
            evidence = self.observe(observer, vm_pid=999, vm_start_time_ticks=777)
            self.assertFalse(evidence.network_namespace_removed)

    def test_open_mount_namespace_fd_blocks_teardown_after_jailer_exit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n")
            process = root / "proc" / "456"
            process.mkdir()
            (process / "task").mkdir()
            (process / "cmdline").write_bytes(b"unrelated")
            (process / "cgroup").write_text("0::/user.slice")
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n"
            )
            (process / "ns").mkdir()
            (process / "ns" / "net").symlink_to("net:[999]")
            (process / "ns" / "mnt").symlink_to("mnt:[999]")
            (process / "fd").mkdir()
            (process / "fd" / "10").symlink_to("mnt:[777]")
            (process / "net").mkdir()
            (process / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\\n"
                " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\\n"
            )
            evidence = self.observe(observer, vm_pid=999, vm_start_time_ticks=777)
            self.assertFalse(evidence.writable_mounts_absent)

    def test_bind_mounted_namespace_handle_blocks_teardown_after_process_exit(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n")
            process = root / "proc" / "123"
            handle = process / "root" / "run" / "jarvis" / "mnt-handle"
            handle.parent.mkdir(parents=True)
            handle.touch()
            inode = handle.stat().st_ino
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n"
                "37 25 0:33 / /run/jarvis/mnt-handle rw,relatime - nsfs nsfs rw\\n",
                encoding="utf-8",
            )
            self.assertTrue(observer._namespace_referenced(inode, "mnt"))

    def test_thread_only_mount_namespace_fd_blocks_teardown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n")
            thread = root / "proc" / "123" / "task" / "124"
            thread.mkdir(parents=True)
            (thread / "ns").mkdir()
            (thread / "ns" / "net").symlink_to("net:[999]")
            (thread / "ns" / "mnt").symlink_to("mnt:[999]")
            (thread / "fd").mkdir()
            (thread / "fd" / "10").symlink_to("mnt:[777]")
            (thread / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n"
            )
            (thread / "net").mkdir()
            (thread / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\\n"
                " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\\n"
            )
            evidence = self.observe(observer, vm_pid=999, vm_start_time_ticks=777)
            self.assertFalse(evidence.writable_mounts_absent)

    def test_tap_moved_to_an_unrelated_namespace_blocks_teardown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n")
            process = root / "proc" / "456"
            process.mkdir()
            (process / "task").mkdir()
            (process / "cmdline").write_bytes(b"unrelated")
            (process / "cgroup").write_text("0::/user.slice")
            (process / "mountinfo").write_text(
                "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\n"
            )
            (process / "ns").mkdir()
            (process / "ns" / "net").symlink_to("net:[999]")
            (process / "ns" / "mnt").symlink_to("mnt:[999]")
            (process / "fd").mkdir()
            (process / "net").mkdir()
            (process / "net" / "dev").write_text(
                "Inter-| Receive | Transmit\n"
                " face |bytes packets errs drop fifo frame compressed multicast|bytes packets errs drop fifo colls carrier compressed\n"
                " tapjarvis1: 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0 0\n"
            )
            evidence = self.observe(observer, vm_pid=999, vm_start_time_ticks=777)
            self.assertFalse(evidence.tap_device_removed)

    def test_tap_in_idle_named_namespace_blocks_teardown(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, "36 25 0:32 / / rw,relatime - ext4 /dev/root rw\\n")
            (observer.netns_root / "otherns").touch()
            def inspect(argv, **kwargs):
                if argv[:3] == ["/usr/sbin/ip", "-n", "otherns"]:
                    return SimpleNamespace(returncode=0, stderr="", stdout="")
                return SimpleNamespace(returncode=1, stderr="Device does not exist", stdout="")
            observer.run = inspect
            evidence = self.observe(observer, vm_pid=999, vm_start_time_ticks=777)
            self.assertFalse(evidence.tap_device_removed)

    def test_unreadable_mount_table_fails_closed(self):
        with TemporaryDirectory() as temp:
            root = Path(temp)
            observer = self.make_observer(root, None)
            with self.assertRaises(ObservationError):
                self.observe(observer)


if __name__ == "__main__":
    unittest.main()
