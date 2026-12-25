import json
import os
import socket
import tempfile
import unittest
from pathlib import Path

from sandbox.firecracker_host.host_service import (
    HostControlService, HostQualificationGate, HostServiceError,
    _canonical, _HEADER, _read_root_config,
)


class HostServiceTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = Path(self.temp.name)
        self.workspace = self.base / "workspace"
        self.workspace.mkdir(mode=0o700)
        self.run_dir = self.base / "run"
        self.run_dir.mkdir(mode=0o700)
        self.now = 10_000_000
        self.manifest_path = self.base / "qualification.json"
        self.manifest = {
            "schema_version": 1,
            "host_id": "host-1",
            "issued_at_ms": self.now - 1000,
            "expires_at_ms": self.now + 60_000,
            "host_config_sha256": "a" * 64,
            "guest_manifest_sha256": "b" * 64,
            "supervisor_commit": "c" * 40,
            "observer_id": "observer-prod-1",
            "observer_signing_key_id": "observer-key-1",
            "owner_id": "owner-1",
            "owner_signing_key_id": "owner-key-1",
            "receipt_signing_key_id": "receipt-key-1",
            "qualifications": sorted([
                "dedicated_kvm_host", "pinned_firecracker_and_jailer",
                "deny_all_guest_egress", "cgroup_limits_readback",
                "immutable_guest_boot_and_mtls_vsock", "independent_observer_qualified",
                "owner_approval_and_receipt_keys_protected",
                "adversarial_teardown_and_recovery_passed",
            ]),
            "signing_key_id": "qualification-key-1",
            "signature": "test-signature",
        }
        self._write_manifest()
        self.calls = []
        self.adapter_result = {
            "state": "verified", "attempt_id": "attempt-001",
            "mission_id": "mission-001", "base_revision": "c" * 40,
            "revision": "c" * 40, "workspace_digest": "d" * 64,
            "checks": ["worker_specialist_tests"],
            "results": [{"check": "worker_specialist_tests",
                         "profile": "worker-specialists", "exit_code": 0,
                         "output": "3 specialist steps passed"}],
            "receipt": {"signature": "signed-receipt"},
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_host_service_unit_uses_volatile_runtime_directory_and_kills_guest_cgroup(self):
        unit_path = (
            Path(__file__).resolve().parents[1]
            / "sandbox/firecracker_host/systemd/jarvis-firecracker-host.service"
        )
        unit = unit_path.read_text(encoding="utf-8")
        self.assertIn("RuntimeDirectory=jarvis-host", unit)
        self.assertIn("RuntimeDirectoryMode=0700", unit)
        self.assertIn("RuntimeDirectoryPreserve=no", unit)
        self.assertIn("KillMode=control-group", unit)

    def _write_manifest(self):
        if self.manifest_path.exists():
            self.manifest_path.chmod(0o600)
        self.manifest_path.write_text(json.dumps(self.manifest, sort_keys=True, separators=(",", ":")))
        self.manifest_path.chmod(0o400)

    def gate(self, *, verifier=lambda *_args: True, now=None):
        return HostQualificationGate(
            manifest_path=str(self.manifest_path), host_id="host-1",
            host_config_sha256="a" * 64, guest_manifest_sha256="b" * 64,
            supervisor_commit="c" * 40, qualification_signing_key_id="qualification-key-1",
            signature_verifier=verifier, expected_owner_uid=os.geteuid(),
            now_ms=now or (lambda: self.now),
        )

    def service(self, *, revision="c" * 40):
        def adapter_factory():
            self.calls.append("factory")
            def adapter(**kwargs):
                self.calls.append(kwargs)
                return self.adapter_result
            return adapter
        return HostControlService(
            socket_path=str(self.run_dir / "host.sock"), socket_gid=os.getegid(),
            allowed_peer_uids={os.geteuid()}, workspace_root=str(self.workspace),
            adapter_factory=adapter_factory, qualification_gate=self.gate(),
            revision_provider=lambda: revision, expected_owner_uid=os.geteuid(),
        )

    def payload(self):
        return {
            "schema_version": 1, "operation": "execute", "request_id": "req-00000001",
            "mission": {
                "id": "mission-001", "tasks": [{"id": "task-1"}],
                "execution_approval": {
                    "mission_id": "mission-001", "task_id": "task-1",
                    "command_profile": "worker-specialists", "signature": "owner-signature",
                },
            },
            "checks": ["worker_specialist_tests"],
            "profiles": ["worker-specialists"], "base_revision": "c" * 40,
        }

    def test_root_config_returns_digest_of_exact_mode_0400_bytes(self):
        config_path = self.base / "service.json"
        config = {
            "schema_version": 1,
            "host_id": "host-1",
            "socket_path": str(self.run_dir / "host.sock"),
            "socket_gid": os.getegid(),
            "allowed_peer_uids": [os.geteuid()],
            "runtime_factory_path": "/opt/jarvis-host/runtime_factory.py",
            "runtime_factory_sha256": "f" * 64,
        }
        raw = json.dumps(config, sort_keys=True, separators=(",", ":")).encode()
        config_path.write_bytes(raw)
        config_path.chmod(0o400)
        loaded, digest = _read_root_config(str(config_path), expected_owner_uid=os.geteuid())
        self.assertEqual(config, loaded)
        self.assertEqual(__import__("hashlib").sha256(raw).hexdigest(), digest)

    def test_root_config_rejects_group_or_world_writable_file(self):
        config_path = self.base / "service-writable.json"
        config = {
            "schema_version": 1,
            "host_id": "host-1",
            "socket_path": str(self.run_dir / "host.sock"),
            "socket_gid": os.getegid(),
            "allowed_peer_uids": [os.geteuid()],
            "runtime_factory_path": "/opt/jarvis-host/runtime_factory.py",
            "runtime_factory_sha256": "f" * 64,
        }
        config_path.write_text(json.dumps(config))
        config_path.chmod(0o600)
        with self.assertRaises(HostServiceError):
            _read_root_config(str(config_path), expected_owner_uid=os.geteuid())

    def test_qualification_accepts_only_external_short_lived_complete_manifest(self):
        self.assertEqual("host-1", self.gate().require_qualified()["host_id"])
        with self.assertRaises(HostServiceError):
            self.gate(verifier=lambda *_args: False).require_qualified()
        with self.assertRaises(HostServiceError):
            self.gate(now=lambda: self.now + 60_000).require_qualified()

    def test_qualification_rejects_unqualified_observer_and_shared_authority_keys(self):
        self.manifest["observer_id"] = "host-observer-unqualified"
        self._write_manifest()
        with self.assertRaises(HostServiceError):
            self.gate().require_qualified()
        self.manifest["observer_id"] = "observer-prod-1"
        self.manifest["receipt_signing_key_id"] = self.manifest["owner_signing_key_id"]
        self._write_manifest()
        with self.assertRaises(HostServiceError):
            self.gate().require_qualified()

    def test_executes_only_qualified_owner_bound_fixed_profile(self):
        response = self.service().handle_payload(self.payload())
        self.assertTrue(response["ok"])
        self.assertEqual("verified", response["status"])
        self.assertEqual("host-1", response["host_id"])
        self.assertEqual(str(self.workspace), self.calls[1]["target"])
        self.assertEqual(["worker_specialist_tests"], response["checks"])

    def test_rejects_stale_source_revision_before_dispatch(self):
        with self.assertRaises(HostServiceError):
            self.service(revision="e" * 40).handle_payload(self.payload())
        self.assertEqual([], self.calls)

    def test_rejects_unknown_fields_and_mismatched_profile_before_dispatch(self):
        extra = self.payload()
        extra["target"] = "/etc"
        with self.assertRaises(HostServiceError):
            self.service().handle_payload(extra)
        mismatch = self.payload()
        mismatch["profiles"] = ["python-tests"]
        with self.assertRaises(HostServiceError):
            self.service().handle_payload(mismatch)
        self.assertEqual([], self.calls)

    def test_rejects_mission_approval_not_bound_to_a_task(self):
        payload = self.payload()
        payload["mission"]["execution_approval"]["task_id"] = "another-task"
        with self.assertRaises(HostServiceError):
            self.service().handle_payload(payload)
        self.assertEqual([], self.calls)

    def test_rejects_unverified_supervisor_output(self):
        self.adapter_result = dict(self.adapter_result, state="blocked", receipt={})
        with self.assertRaises(HostServiceError):
            self.service().handle_payload(self.payload())

    def test_local_socket_checks_kernel_peer_credentials(self):
        service = self.service()
        sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            raw = _canonical(self.payload())
            sender.sendall(_HEADER.pack(len(raw)) + raw)
            service._handle_connection(receiver)
            size = _HEADER.unpack(sender.recv(_HEADER.size))[0]
            response = bytearray()
            while len(response) < size:
                response.extend(sender.recv(size - len(response)))
            self.assertEqual("verified", json.loads(response.decode())["status"])
        finally:
            sender.close()
            receiver.close()


if __name__ == "__main__":
    unittest.main()
