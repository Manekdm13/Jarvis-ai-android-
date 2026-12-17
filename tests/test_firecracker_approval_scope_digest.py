import unittest

from sandbox.firecracker_host.approval import approval_scope_digest


class ApprovalScopeDigestTests(unittest.TestCase):
    def setUp(self):
        self.approval = {
            "schema_version": 1,
            "owner_id": "owner-1",
            "mission_id": "mission-1",
            "attempt_id": "attempt-1",
            "task_id": "mission-1",
            "workspace_digest": "a" * 64,
            "fencing_token": "b" * 64,
            "command_profile": "python-tests",
            "allowed_paths": ["scripts", "tests"],
            "resource_limits": {
                "cpu_millis": 1000,
                "memory_bytes": 512 * 1024 * 1024,
                "disk_bytes": 1024 * 1024 * 1024,
                "pids": 32,
                "wall_clock_ms": 60000,
                "output_bytes": 1024 * 1024,
            },
            "network_policy": "deny_all",
            "issued_at_ms": 1000,
            "expires_at_ms": 2000,
            "signing_key_id": "owner-key-1",
            "signature": "detached-signature",
        }

    def test_scope_digest_does_not_depend_on_final_workspace_digest(self):
        original = approval_scope_digest(self.approval)
        changed = dict(self.approval, workspace_digest="c" * 64, signature="different")
        self.assertEqual(original, approval_scope_digest(changed))

    def test_scope_digest_binds_execution_authorization_fields(self):
        original = approval_scope_digest(self.approval)
        changed = dict(self.approval, command_profile="python-compile")
        self.assertNotEqual(original, approval_scope_digest(changed))
        changed = dict(self.approval, allowed_paths=["scripts"])
        self.assertNotEqual(original, approval_scope_digest(changed))
        changed = dict(self.approval, fencing_token="d" * 64)
        self.assertNotEqual(original, approval_scope_digest(changed))


if __name__ == "__main__":
    unittest.main()
