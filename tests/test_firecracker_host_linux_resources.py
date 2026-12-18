import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from sandbox.firecracker_host.linux_resources import (
    LinuxIsolationError,
    LinuxResourceManager,
)


class FakeHost:
    def __init__(self, netns_root, cgroup_parent):
        self.commands = []
        self.netns_root = netns_root
        self.cgroup_parent = cgroup_parent
        self.netns = set()
        self.files = {
            cgroup_parent + "/cgroup.controllers": "cpu memory pids io",
            cgroup_parent + "/cgroup.subtree_control": "+cpu +memory +pids +io",
        }
        self.ruleset = (
            "chain input { type filter hook input priority 0; policy drop; }\n"
            "chain output { type filter hook output priority 0; policy drop; }\n"
            "chain forward { type filter hook forward priority 0; policy drop; }"
        )
        self.fail_readback = False
        self.kill_effective = True
        self.kill_control_available = True

    def read(self, path):
        if path.endswith("/cgroup.procs"):
            return self.files.get(path, "")
        if path.endswith("/cgroup.events"):
            procs = self.files.get(path[:-len("cgroup.events")] + "cgroup.procs", "")
            return "populated " + ("1" if procs.strip() else "0") + "\nfrozen 0"
        if path not in self.files:
            raise OSError("missing fake control")
        return self.files[path]

    def write(self, path, value):
        self.files[path] = value
        if path.endswith("/cgroup.kill") and value == "1" and self.kill_effective:
            self.files[path[:-len("cgroup.kill")] + "cgroup.procs"] = ""

    def exists(self, path):
        if path.endswith("/cgroup.kill"):
            return self.kill_control_available
        if path == self.netns_root:
            return True
        if path.startswith(self.netns_root + "/"):
            return path.rsplit("/", 1)[-1] in self.netns
        return False

    def run(self, argv, *, input_text=None, timeout=10):
        self.commands.append(list(argv))
        if argv[:4] == ["/usr/sbin/ip", "netns", "add", argv[3]]:
            self.netns.add(argv[3])
        elif argv[:4] == ["/usr/sbin/ip", "netns", "del", argv[3]]:
            self.netns.discard(argv[3])
        if argv[-4:] == ["list", "table", "inet", argv[-1]]:
            output = "chain input { policy accept; }" if self.fail_readback else self.ruleset
            return subprocess.CompletedProcess(argv, 0, output, "")
        return subprocess.CompletedProcess(argv, 0, "", "")


class LinuxResourceManagerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        parent = Path(self.temp.name) / "delegated"
        parent.mkdir(mode=0o755)
        self.parent = str(parent)
        self.netns_root = str(Path(self.temp.name) / "netns")
        Path(self.netns_root).mkdir()
        self.host = FakeHost(self.netns_root, self.parent)
        self.manager = LinuxResourceManager(
            cgroup_parent=self.parent,
            netns_root=self.netns_root,
            runner=self.host.run,
            euid=lambda: 0,
            expected_owner_uid=os.stat(self.parent).st_uid,
            io_device=(8, 1),
            exists=self.host.exists,
            read_text=self.host.read,
            write_text=self.host.write,
            stat_path=lambda _path: SimpleNamespace(st_ino=12345),
            kill_timeout_seconds=0.05,
        )

    def limits(self):
        return {"cpu_millis": 1500, "memory_bytes": 1024**3, "pids": 96,
                "io_read_bps": 8 * 1024**2, "io_write_bps": 4 * 1024**2}

    def test_creates_exact_cgroup_limits_and_default_drop_inside_netns(self):
        boundary = self.manager.create("attempt-123", self.limits())

        self.assertEqual(stat.S_IMODE(os.stat(boundary.cgroup_path).st_mode), 0o755)
        self.assertEqual(self.host.files[boundary.cgroup_path + "/cpu.max"], "150000 100000")
        self.assertEqual(self.host.files[boundary.cgroup_path + "/memory.max"], str(1024**3))
        self.assertEqual(self.host.files[boundary.cgroup_path + "/memory.swap.max"], "0")
        self.assertEqual(self.host.files[boundary.cgroup_path + "/pids.max"], "96")
        self.assertEqual(self.host.files[boundary.cgroup_path + "/io.max"],
                         "8:1 rbps=8388608 wbps=4194304")
        nft_commands = [c for c in self.host.commands if "/usr/sbin/nft" in c]
        self.assertEqual(len(nft_commands), 5)
        self.assertTrue(all(c[:4] == ["/usr/sbin/ip", "netns", "exec", boundary.netns_name] for c in nft_commands))
        self.assertTrue(any(c[-4:] == ["tuntap", "add", "dev", boundary.tap_name, "mode", "tap"][-4:] for c in self.host.commands))

    def test_accepts_kernel_named_filter_priority(self):
        self.host.ruleset = (
            "chain input { type filter hook input priority filter; policy drop; }\n"
            "chain output { type filter hook output priority filter; policy drop; }\n"
            "chain forward { type filter hook forward priority filter; policy drop; }"
        )
        self.manager.create("attempt-123", self.limits())

    def test_rejects_accept_policy_on_any_individual_chain(self):
        self.host.ruleset = (
            "chain input { type filter hook input priority 0; policy drop; }\n"
            "chain output { type filter hook output priority 0; policy accept; }\n"
            "chain forward { type filter hook forward priority 0; policy drop; }"
        )
        with self.assertRaisesRegex(LinuxIsolationError, "default-drop policy readback"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())

    def test_rejects_extra_accept_rule_even_when_chain_policy_is_drop(self):
        self.host.ruleset = (
            "chain input { type filter hook input priority 0; policy drop; }\n"
            "chain output { type filter hook output priority 0; policy drop; ip protocol tcp accept; }\n"
            "chain forward { type filter hook forward priority 0; policy drop; }"
        )
        with self.assertRaisesRegex(LinuxIsolationError, "Unexpected nftables rule"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())

    def test_rejects_unrecognized_extra_chain(self):
        self.host.ruleset += "\nchain extra { type filter hook input priority 0; policy accept; }"
        with self.assertRaisesRegex(LinuxIsolationError, "default-drop policy readback"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())

    def test_rejects_duplicate_base_chain(self):
        self.host.ruleset += "\nchain input { type filter hook input priority 0; policy drop; }"
        with self.assertRaisesRegex(LinuxIsolationError, "default-drop policy readback"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())

    def test_rejects_chain_with_wrong_hook_even_when_drop_policy_exists(self):
        self.host.ruleset = (
            "chain input { type filter hook input priority 0; policy drop; }\n"
            "chain output { type filter hook input priority 0; policy drop; }\n"
            "chain forward { type filter hook forward priority 0; policy drop; }"
        )
        with self.assertRaisesRegex(LinuxIsolationError, "default-drop policy readback"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())

    def test_rejects_over_cap_before_any_host_side_effect(self):
        with self.assertRaises(LinuxIsolationError):
            self.manager.create("attempt-123", dict(self.limits(), pids=513))
        self.assertEqual(self.host.commands, [])
        self.assertEqual(self.host.netns, set())


    def test_rejects_unimplemented_extra_resource_limits(self):
        limits = dict(self.limits(), disk_bytes=1024**3)
        with self.assertRaisesRegex(LinuxIsolationError, "Exact CPU, memory, PID, and block-I/O"):
            self.manager.create("attempt-123", limits)
        self.assertEqual(self.host.commands, [])

    def test_rejects_io_limits_without_trusted_device_binding(self):
        manager = LinuxResourceManager(
            cgroup_parent=self.parent, netns_root=self.netns_root,
            runner=self.host.run, euid=lambda: 0,
            expected_owner_uid=os.stat(self.parent).st_uid,
            exists=self.host.exists, read_text=self.host.read, write_text=self.host.write,
        )
        with self.assertRaisesRegex(LinuxIsolationError, "trusted block-device"):
            manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.commands, [])

    def test_rejects_unsafe_attempt_identifier(self):
        with self.assertRaises(LinuxIsolationError):
            self.manager.create("../escape", self.limits())
        self.assertEqual(self.host.commands, [])

    def test_rejects_non_root_service(self):
        manager = LinuxResourceManager(
            cgroup_parent=self.parent,
            netns_root=self.netns_root,
            runner=self.host.run,
            euid=lambda: 1000,
            expected_owner_uid=os.stat(self.parent).st_uid,
            io_device=(8, 1),
            exists=self.host.exists,
            read_text=self.host.read,
            write_text=self.host.write,
        )
        with self.assertRaisesRegex(LinuxIsolationError, "root service"):
            manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.commands, [])

    def test_rejects_private_cgroup_parent_unreadable_by_observer(self):
        private_parent = Path(self.temp.name) / "private-cgroup"
        private_parent.mkdir(mode=0o700)
        manager = LinuxResourceManager(
            cgroup_parent=str(private_parent),
            netns_root=self.netns_root,
            runner=self.host.run,
            euid=lambda: 0,
            expected_owner_uid=os.stat(private_parent).st_uid,
            io_device=(8, 1),
            exists=self.host.exists,
            read_text=self.host.read,
            write_text=self.host.write,
            stat_path=lambda _path: SimpleNamespace(st_ino=12345),
        )
        with self.assertRaisesRegex(LinuxIsolationError, "mode 0755"):
            manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.commands, [])

    def test_rejects_kernel_without_cgroup_kill_before_network_setup(self):
        self.host.kill_control_available = False
        with self.assertRaisesRegex(LinuxIsolationError, "cgroup.kill support"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.commands, [])
        self.assertFalse(any(Path(self.parent).glob("attempt-123")))

    def test_rejects_missing_controller_without_side_effect(self):
        self.host.files[self.parent + "/cgroup.controllers"] = "cpu memory"
        with self.assertRaisesRegex(LinuxIsolationError, "controllers"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.commands, [])

    def test_network_policy_readback_failure_rolls_back_in_dependency_order(self):
        self.host.fail_readback = True
        with self.assertRaisesRegex(LinuxIsolationError, "readback"):
            self.manager.create("attempt-123", self.limits())
        self.assertEqual(self.host.netns, set())
        self.assertFalse(any(Path(self.parent).glob("attempt-123")))
        nft_delete = next(i for i, command in enumerate(self.host.commands)
                          if command[-5:] == ["/usr/sbin/nft", "delete", "table", "inet", "jv_attempt_123"])
        netns_delete = next(i for i, command in enumerate(self.host.commands)
                            if command == ["/usr/sbin/ip", "netns", "del", "jv-attempt-123"])
        self.assertLess(nft_delete, netns_delete)

    def test_terminate_kills_all_remaining_processes_before_teardown(self):
        boundary = self.manager.create("attempt-123", self.limits())
        self.host.files[boundary.cgroup_path + "/cgroup.procs"] = "4321"
        self.manager.terminate(boundary)
        self.assertEqual(self.host.files[boundary.cgroup_path + "/cgroup.kill"], "1")
        self.assertEqual(self.host.files[boundary.cgroup_path + "/cgroup.procs"], "")
        self.assertNotIn("attempt-123", self.manager._active)

    def test_terminate_fails_closed_when_cgroup_tree_does_not_empty(self):
        boundary = self.manager.create("attempt-123", self.limits())
        self.host.kill_effective = False
        self.host.files[boundary.cgroup_path + "/cgroup.procs"] = "4321"
        with self.assertRaisesRegex(LinuxIsolationError, "remained populated"):
            self.manager.terminate(boundary)
        self.assertIn("attempt-123", self.manager._active)

    def test_local_observation_never_claims_independence(self):
        boundary = self.manager.create("attempt-123", self.limits())
        observed = self.manager.observe_local_state(boundary)
        self.assertFalse(observed["independent"])
        self.assertFalse(observed["qualified"])


if __name__ == "__main__":
    unittest.main()
