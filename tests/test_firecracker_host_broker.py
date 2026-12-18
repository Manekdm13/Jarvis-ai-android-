import json
import os
import socket
import struct
import tempfile
import threading
import unittest
from pathlib import Path

from sandbox.firecracker_host.host_broker import (
    HostBroker, HostBrokerError, _HEADER, _read_exact, _read_broker_config, _unix_host_request,
)


class HostBrokerTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        now_ms = int(__import__("time").time() * 1000)
        approval = {
            "schema_version": 1,
            "owner_id": "owner-1",
            "mission_id": "mission-001",
            "attempt_id": "attempt-001",
            "task_id": "task-001",
            "workspace_digest": "b" * 64,
            "fencing_token": "c" * 64,
            "command_profile": "worker-specialists",
            "allowed_paths": ["worker/src", "worker/test"],
            "resource_limits": {
                "cpu_millis": 2000, "memory_bytes": 2 * 1024**3,
                "disk_bytes": 4 * 1024**3, "pids": 128,
                "wall_clock_ms": 60_000, "output_bytes": 1024 * 1024,
            },
            "network_policy": "deny_all",
            "issued_at_ms": now_ms,
            "expires_at_ms": now_ms + 60_000,
            "signing_key_id": "owner-ed25519-1",
            "signature": "owner-signed-approval",
        }
        self.request = {
            "schema_version": 1,
            "operation": "execute",
            "request_id": "dispatch-12345678",
            "mission": {
                "id": "mission-001",
                "approved_by_user": True,
                "tasks": [{"id": "task-001"}],
                "execution_approval": approval,
            },
            "checks": ["worker_specialist_tests"],
            "profiles": ["worker-specialists"],
            "base_revision": "a" * 40,
        }
        self.task = {
            "id": "dispatch-12345678",
            "action": "firecracker_execution",
            "claim_token": "claim-" + "x" * 40,
            "payload": {
                "mission": self.request["mission"],
                "checks": self.request["checks"],
                "profiles": self.request["profiles"],
                "base_revision": self.request["base_revision"],
            },
        }

    def broker(self, *, response=None, task=None, host_error=None, empty=False):
        response = response or {
            "ok": True, "status": "verified",
            "request_id": self.request["request_id"], "host_id": "host-prod-01",
            "mission_id": "mission-001", "attempt_id": "attempt-001",
            "base_revision": "a" * 40, "revision": "a" * 40,
            "workspace_digest": "b" * 64,
            "checks": ["worker_specialist_tests"],
            "receipt": {"signature": "signed-receipt", "signing_key_id": "receipt-key-1"},
            "results": [{"output": "must not be persisted"}],
        }
        def http(method, url, token, payload=None):
            self.calls.append((method, url, token, payload))
            if method == "GET":
                return {"ok": True, "task": None if empty else (task if task is not None else self.task)}
            if url.endswith("/renew"):
                return {"ok": True, "task_id": payload["task_id"]}
            return {"ok": True, "task_id": payload["task_id"], "status": payload["status"]}
        def host(_path, payload):
            self.calls.append(("HOST", _path, payload))
            if host_error:
                raise host_error
            return response
        return HostBroker(
            gateway_url="https://gateway.example",
            device_id="host-prod-01",
            device_token="host-token-" + "t" * 40,
            socket_path="/run/jarvis-host/host.sock",
            http_json=http,
            host_request=host,
            renew_interval_seconds=30,
        )

    def test_valid_task_is_forwarded_exactly_and_only_signed_summary_is_reported(self):
        broker = self.broker()
        self.assertTrue(broker.run_once())
        host_call = next(call for call in self.calls if call[0] == "HOST")
        self.assertEqual(self.request, host_call[2])
        result_call = [call for call in self.calls if call[0] == "POST" and call[1].endswith("/result")][0]
        self.assertEqual("completed", result_call[3]["status"])
        self.assertEqual("signed-receipt", result_call[3]["result"]["receipt"]["signature"])
        self.assertNotIn("must not be persisted", json.dumps(result_call[3]))

    def test_empty_queue_does_not_contact_host(self):
        broker = self.broker(empty=True)
        self.assertFalse(broker.run_once())
        self.assertFalse(any(call[0] == "HOST" for call in self.calls))

    def test_wrong_action_and_arbitrary_command_shape_fail_closed(self):
        task = dict(self.task, action="shell")
        broker = self.broker(task=task)
        broker.run_once()
        self.assertFalse(any(call[0] == "HOST" for call in self.calls))
        result = [call for call in self.calls if call[0] == "POST" and call[1].endswith("/result")][0]
        self.assertEqual("failed", result[3]["status"])
        self.assertEqual("task_schema_or_action_rejected", result[3]["result"]["error_code"])

    def test_profile_revision_and_payload_fields_are_allowlisted(self):
        for mutate in (
            lambda payload: payload.update(profiles=["python-tests"], checks=["worker_specialist_tests"]),
            lambda payload: payload.update(base_revision="not-a-commit"),
            lambda payload: payload.update(shell="id"),
        ):
            task = json.loads(json.dumps(self.task))
            mutate(task["payload"])
            broker = self.broker(task=task)
            broker.run_once()
            self.assertFalse(any(call[0] == "HOST" for call in self.calls))
            self.calls.clear()


    def test_malformed_or_mismatched_owner_approval_never_reaches_host_socket(self):
        mutations = (
            lambda approval: approval.update(signature=""),
            lambda approval: approval.update(task_id="task-not-in-mission"),
            lambda approval: approval.update(command_profile="python-tests"),
            lambda approval: approval.update(network_policy="allow_all"),
            lambda approval: approval.update(unexpected="field"),
            lambda approval: approval.update(expires_at_ms=approval["issued_at_ms"] - 1),
        )
        for mutate in mutations:
            task = json.loads(json.dumps(self.task))
            approval = task["payload"]["mission"]["execution_approval"]
            mutate(approval)
            broker = self.broker(task=task)
            broker.run_once()
            self.assertFalse(any(call[0] == "HOST" for call in self.calls))
            result = [call for call in self.calls if call[0] == "POST" and call[1].endswith("/result")][0]
            self.assertEqual("failed", result[3]["status"])
            self.calls.clear()

    def test_host_broker_checks_approval_shape_but_does_not_claim_to_verify_owner_signature(self):
        request = HostBroker._execution_request(self.task)
        self.assertEqual("owner-ed25519-1", request["mission"]["execution_approval"]["signing_key_id"])
        # Cryptographic verification remains exclusively in the pinned host
        # workspace request builder; this layer rejects malformed scope only.

    def test_active_task_lease_is_renewed_for_the_host_identity(self):
        broker = self.broker()
        class StopAfterOneRenewal:
            def __init__(self):
                self.calls = 0
            def wait(self, _seconds):
                self.calls += 1
                return self.calls > 1
        lost = threading.Event()
        broker._renew_lease(
            "dispatch-12345678", "claim-" + "x" * 40,
            StopAfterOneRenewal(), lost,
        )
        self.assertFalse(lost.is_set())
        renewals = [call for call in self.calls if call[0] == "POST" and call[1].endswith("/renew")]
        self.assertEqual(1, len(renewals))
        self.assertEqual("host-prod-01", renewals[0][3]["device_id"])

    def test_host_receipt_must_bind_host_request_mission_and_revision(self):
        bad = {
            "ok": True, "status": "verified", "request_id": "other",
            "host_id": "host-prod-01", "mission_id": "mission-001",
            "attempt_id": "attempt-001", "base_revision": "a" * 40,
            "revision": "a" * 40, "workspace_digest": "b" * 64,
            "checks": ["worker_specialist_tests"],
            "receipt": {"signature": "signed", "signing_key_id": "key"},
        }
        broker = self.broker(response=bad)
        broker.run_once()
        result = [call for call in self.calls if call[0] == "POST" and call[1].endswith("/result")][0]
        self.assertEqual("failed", result[3]["status"])
        self.assertEqual("host_receipt_or_identity_binding_rejected", result[3]["result"]["error_code"])

    def test_local_socket_peer_uid_is_verified_before_owner_payload_is_sent(self):
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp) / "host.sock")
            server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            server.bind(path)
            os.chmod(path, 0o660)
            server.listen(1)
            received = {}
            def serve():
                conn, _ = server.accept()
                with conn:
                    size = _HEADER.unpack(_read_exact(conn, _HEADER.size))[0]
                    received.update(json.loads(_read_exact(conn, size).decode("utf-8")))
                    response = json.dumps({"ok": True}).encode("utf-8")
                    conn.sendall(_HEADER.pack(len(response)) + response)
            thread = threading.Thread(target=serve)
            thread.start()
            try:
                response = _unix_host_request(
                    path, self.request, expected_peer_uid=os.geteuid()
                )
                self.assertEqual({"ok": True}, response)
                self.assertEqual(self.request, received)
            finally:
                thread.join(timeout=2)
                server.close()

    def test_gateway_must_be_https_and_host_identity_and_token_are_valid(self):
        with self.assertRaises(HostBrokerError):
            HostBroker(gateway_url="http://gateway.example", device_id="host-prod-01",
                       device_token="host-token-" + "t" * 40, socket_path="/run/host.sock")
        with self.assertRaises(HostBrokerError):
            HostBroker(gateway_url="https://gateway.example", device_id="../host",
                       device_token="host-token-" + "t" * 40, socket_path="/run/host.sock")
        with self.assertRaises(HostBrokerError):
            HostBroker(gateway_url="https://gateway.example", device_id="host-prod-01",
                       device_token="short", socket_path="/run/host.sock")

    def test_lease_renewal_failure_marks_the_claim_lost(self):
        broker = self.broker()
        original = broker.http_json
        def reject_renewal(method, url, token, payload=None):
            if url.endswith("/renew"):
                return {"ok": False}
            return original(method, url, token, payload)
        broker.http_json = reject_renewal
        class StopAfterRejectedRenewal:
            def __init__(self):
                self.calls = 0
            def wait(self, _seconds):
                self.calls += 1
                return self.calls > 1
        lost = threading.Event()
        broker._renew_lease(
            "dispatch-12345678", "claim-" + "x" * 40,
            StopAfterRejectedRenewal(), lost,
        )
        self.assertTrue(lost.is_set())

    def test_config_is_root_owned_private_and_schema_exact(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "broker.json"
            config = {
                "schema_version": 1, "gateway_url": "https://gateway.example",
                "device_id": "host-prod-01", "device_token": "host-token-" + "t" * 40,
                "socket_path": "/run/jarvis-host/host.sock", "poll_interval_seconds": 3,
            }
            path.write_text(json.dumps(config))
            path.chmod(0o440)
            loaded = _read_broker_config(str(path), expected_owner_uid=os.geteuid())
            self.assertEqual(config, loaded)
            path.chmod(0o460)
            with self.assertRaises(HostBrokerError):
                _read_broker_config(str(path), expected_owner_uid=os.geteuid())


if __name__ == "__main__":
    unittest.main()
