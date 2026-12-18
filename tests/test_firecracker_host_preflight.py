import importlib.util
from pathlib import Path
import unittest


MODULE = Path(__file__).resolve().parents[1] / "sandbox" / "firecracker_host" / "preflight.py"
SPEC = importlib.util.spec_from_file_location("jarvis_firecracker_host_preflight", MODULE)
preflight = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(preflight)


class FirecrackerHostPreflightTests(unittest.TestCase):
    def ready_probes(self):
        return {
            "machine": lambda: "x86_64",
            "system": lambda: "Linux",
            "euid": lambda: 0,
            "cgroups": lambda: {"cpu", "memory", "pids", "io"},
            "cgroup_kill": lambda: True,
            "kvm": lambda path: True,
            "memory": lambda: 8 * 1024**3,
            "disk": lambda: 40 * 1024**3,
            "which": lambda name: "/usr/bin/" + name,
            "version": lambda binary: (True, "test-version"),
        }

    def test_all_prerequisites_report_candidate_only_not_execution_ready(self):
        result = preflight.inspect_host(self.ready_probes())
        self.assertEqual("candidate_host_ready_for_security_qualification", result["status"])
        self.assertFalse(result["ready_for_execution"])
        self.assertFalse(result["execution_enabled"])
        self.assertEqual([], result["failed_checks"])

    def test_missing_pid_controller_blocks_candidate(self):
        probes = self.ready_probes()
        probes["cgroups"] = lambda: {"cpu", "memory", "io"}
        result = preflight.inspect_host(probes)
        self.assertEqual("host_prerequisites_missing", result["status"])
        self.assertIn("cgroup_v2_controllers", result["failed_checks"])

    def test_missing_recursive_cgroup_kill_blocks_candidate(self):
        probes = self.ready_probes()
        probes["cgroup_kill"] = lambda: False
        result = preflight.inspect_host(probes)
        self.assertIn("cgroup_recursive_kill", result["failed_checks"])

    def test_missing_kvm_blocks_candidate(self):
        probes = self.ready_probes()
        probes["kvm"] = lambda path: False
        result = preflight.inspect_host(probes)
        self.assertIn("kvm_device", result["failed_checks"])

    def test_unprivileged_service_blocks_candidate(self):
        probes = self.ready_probes()
        probes["euid"] = lambda: 1000
        result = preflight.inspect_host(probes)
        self.assertIn("privileged_host_service", result["failed_checks"])

    def test_resource_floors_are_enforced(self):
        probes = self.ready_probes()
        probes["memory"] = lambda: 512 * 1024**2
        probes["disk"] = lambda: 1024**3
        result = preflight.inspect_host(probes)
        self.assertIn("memory_floor", result["failed_checks"])
        self.assertIn("dedicated_disk_floor", result["failed_checks"])


if __name__ == "__main__":
    unittest.main()
