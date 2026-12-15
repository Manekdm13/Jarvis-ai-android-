import hashlib
import unittest

from sandbox.firecracker_host.protocol import (
    ProtocolError,
    execution_receipt_payload,
    validate_execution_receipt,
    validate_workspace_manifest,
    workspace_manifest_digest,
)


class FirecrackerProtocolTests(unittest.TestCase):
    def setUp(self):
        self.expected = {
            "expected_attempt_id": "attempt-123",
            "expected_task_id": "task-source",
            "expected_approval_scope_digest": "a" * 64,
            "expected_fencing_token": "b" * 64,
            "allowed_paths": ["worker/src", "worker/test"],
        }

    def manifest(self):
        value = {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "task_id": "task-source",
            "approval_scope_digest": "a" * 64,
            "fencing_token": "b" * 64,
            "files": [{
                "path": "worker/src/feature.ts",
                "size": 17,
                "sha256": hashlib.sha256(b"export const x=1").hexdigest(),
                "mode": 0o644,
            }],
        }
        value["workspace_digest"] = workspace_manifest_digest(value)
        return value

    def test_valid_manifest_is_bound_to_approval_and_fence(self):
        result = validate_workspace_manifest(self.manifest(), **self.expected)
        self.assertEqual("attempt-123", result["attempt_id"])
        self.assertEqual(1, result["file_count"])
        self.assertEqual(17, result["total_bytes"])

    def test_manifest_digest_tampering_is_rejected(self):
        value = self.manifest()
        value["files"][0]["size"] = 18
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)

    def test_path_traversal_absolute_and_backslash_are_rejected(self):
        for path in ("../escape", "/etc/passwd", "worker/src/../secrets", "worker\\src\\x.ts"):
            value = self.manifest()
            value["files"][0]["path"] = path
            value["workspace_digest"] = workspace_manifest_digest(value)
            with self.subTest(path=path), self.assertRaises(ProtocolError):
                validate_workspace_manifest(value, **self.expected)

    def test_credentials_and_symlink_like_entries_are_rejected(self):
        value = self.manifest()
        value["files"][0]["path"] = "worker/src/.env.production"
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)
        value = self.manifest()
        value["files"][0]["type"] = "symlink"
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)

    def test_duplicate_casefolded_paths_and_out_of_scope_paths_are_rejected(self):
        value = self.manifest()
        value["files"].append(dict(value["files"][0], path="WORKER/src/feature.ts"))
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)
        value = self.manifest()
        value["files"][0]["path"] = "docs/secret.md"
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)

    def test_size_and_mode_budgets_are_enforced(self):
        value = self.manifest()
        value["files"][0]["size"] = 9 * 1024 * 1024
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)
        value = self.manifest()
        value["files"][0]["mode"] = 0o777
        value["workspace_digest"] = workspace_manifest_digest(value)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(value, **self.expected)

    def receipt(self):
        value = {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "task_id": "task-source",
            "approval_scope_digest": "a" * 64,
            "workspace_digest": "c" * 64,
            "fencing_token": "b" * 64,
            "sandbox_id": "vm-123",
            "exit_code": 0,
            "started_at_ms": 1000,
            "finished_at_ms": 5000,
            "output_bytes": 10,
            "output_digest": "d" * 64,
            "network_policy": "deny_all",
            "secrets_exposed": False,
            "enforced_limits": {
                "cpu_millis": 2000, "memory_bytes": 2 * 1024**3,
                "disk_bytes": 4 * 1024**3, "pids": 128,
                "wall_clock_ms": 60000, "output_bytes": 1024 * 1024,
            },
            "resource_enforcement": {
                "cpu": True, "memory": True, "disk": True,
                "pids": True, "wall_clock": True, "output": True,
            },
            "checks": {"source_tests": "passed", "worker_typecheck": "passed"},
            "teardown": {
                "confirmed": True, "vm_destroyed": True, "cgroup_empty": True,
                "process_tree_empty": True, "remaining_processes": 0,
                "observer_id": "host-lifecycle-observer-1",
            },
            "signing_key_id": "host-key-1",
            "signature": "test-signature",
        }
        return value

    def validate_receipt(self, receipt, verifier=lambda payload, signature, key_id: True):
        return validate_execution_receipt(
            receipt,
            expected_attempt_id="attempt-123",
            expected_task_id="task-source",
            expected_approval_scope_digest="a" * 64,
            expected_workspace_digest="c" * 64,
            expected_fencing_token="b" * 64,
            required_checks=["source_tests", "worker_typecheck"],
            expected_resource_limits={
                "cpu_millis": 2000, "memory_bytes": 2 * 1024**3,
                "disk_bytes": 4 * 1024**3, "pids": 128,
                "wall_clock_ms": 60000, "output_bytes": 1024 * 1024,
            },
            signature_verifier=verifier,
        )

    def test_valid_signed_receipt_requires_independent_teardown(self):
        result = self.validate_receipt(self.receipt())
        self.assertTrue(result["verified"])
        self.assertTrue(result["teardown_confirmed"])

    def test_missing_or_invalid_signature_fails_closed(self):
        value = self.receipt()
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value, verifier=None)
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value, verifier=lambda *args: False)

    def test_stale_fence_or_wrong_workspace_is_rejected(self):
        for field, replacement in (("fencing_token", "e" * 64), ("workspace_digest", "f" * 64)):
            value = self.receipt()
            value[field] = replacement
            with self.subTest(field=field), self.assertRaises(ProtocolError):
                self.validate_receipt(value)

    def test_receipt_cannot_claim_success_without_checks_and_teardown(self):
        for mutate in (
            lambda x: x["checks"].update({"worker_typecheck": "failed"}),
            lambda x: x["teardown"].update({"vm_destroyed": False}),
            lambda x: x["teardown"].update({"remaining_processes": 1}),
            lambda x: x["teardown"].update({"remaining_processes": False}),
            lambda x: x.update({"network_policy": "allow_all"}),
            lambda x: x.update({"secrets_exposed": True}),
            lambda x: x.update({"exit_code": -1}),
        ):
            value = self.receipt()
            mutate(value)
            with self.assertRaises(ProtocolError):
                self.validate_receipt(value)

    def test_resource_limits_must_match_approval_and_be_enforced(self):
        value = self.receipt()
        value["enforced_limits"]["pids"] = 4096
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value)
        value = self.receipt()
        value["resource_enforcement"]["pids"] = False
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value)
        value = self.receipt()
        value["output_bytes"] = 2 * 1024 * 1024
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value)

    def test_approved_resource_limits_cannot_exceed_host_hard_caps(self):
        value = self.receipt()
        value["enforced_limits"]["pids"] = 513
        with self.assertRaises(ProtocolError):
            self.validate_receipt(value)

    def test_signature_covers_every_receipt_field_except_signature(self):
        value = self.receipt()
        first = execution_receipt_payload(value)
        value["exit_code"] = 1
        self.assertNotEqual(first, execution_receipt_payload(value))

    def test_boolean_schema_version_is_not_accepted_as_integer_one(self):
        manifest = self.manifest()
        manifest["schema_version"] = True
        manifest["workspace_digest"] = workspace_manifest_digest(manifest)
        with self.assertRaises(ProtocolError):
            validate_workspace_manifest(manifest, **self.expected)

        receipt = self.receipt()
        receipt["schema_version"] = True
        with self.assertRaises(ProtocolError):
            self.validate_receipt(receipt)

    def test_non_integer_zero_teardown_count_is_rejected(self):
        receipt = self.receipt()
        receipt["teardown"]["remaining_processes"] = 0.0
        with self.assertRaises(ProtocolError):
            self.validate_receipt(receipt)


if __name__ == "__main__":
    unittest.main()
