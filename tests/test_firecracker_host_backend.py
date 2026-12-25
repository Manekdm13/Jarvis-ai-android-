import base64
import hashlib
import stat
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sandbox.firecracker_host.host_backend import (
    FirecrackerHostBackend, HostBackendError, _require_volatile_staging_root,
    validate_guest_response,
)



class _StartupAuthority:
    def __init__(self, fail_recovery):
        self.fail_recovery = fail_recovery
        self.recovery_calls = 0

    def _material(self, _request):
        return {}

    def guest_runner(self, _request, _vm):
        return {}

    def release(self, _request):
        return None

    def recover_pending_revocations(self):
        self.recovery_calls += 1
        if self.fail_recovery:
            raise RuntimeError("CA revocation is unavailable")


class HostStartupRevocationGateTests(unittest.TestCase):
    def test_host_backend_refuses_start_when_pending_revocation_recovery_fails(self):
        root = Path("/run/jarvis-host/staging")
        authority = _StartupAuthority(fail_recovery=True)
        credential_disk_builder = SimpleNamespace(
            build=lambda *_args, **_kwargs: None,
            credential_provider=authority._material,
        )
        cid_registry = SimpleNamespace(
            reserve=lambda _attempt_id: 10,
            release_after_verified_teardown=lambda _attempt_id: None,
        )
        original_is_dir = Path.is_dir
        original_stat = Path.stat

        def checked_is_dir(path):
            return True if path == root else original_is_dir(path)

        def checked_stat(path, *args, **kwargs):
            if path == root:
                return SimpleNamespace(st_mode=stat.S_IFDIR | 0o700, st_uid=0)
            return original_stat(path, *args, **kwargs)

        with (
            patch("sandbox.firecracker_host.host_backend.os.geteuid", return_value=0),
            patch.object(Path, "is_dir", checked_is_dir),
            patch.object(Path, "stat", checked_stat),
        ):
            with self.assertRaisesRegex(HostBackendError, "startup is blocked"):
                FirecrackerHostBackend(
                    staging_root=str(root),
                    resource_manager=object(),
                    jailer_config_factory=lambda *_args: None,
                    allowed_paths=lambda _request: ["/workspace"],
                    claim_attempt_once=lambda _request: None,
                    guest_runner=authority.guest_runner,
                    guest_credential_disk_builder=credential_disk_builder,
                    credential_releaser=authority.release,
                    output_quarantiner=lambda *_args: {},
                    teardown_observer=lambda *_args: ({}, {}),
                    verify_observer_attestation=lambda *_args: True,
                    receipt_signer=lambda *_args: {},
                    receipt_verifier=lambda *_args: True,
                    quarantine=lambda *_args: None,
                    guest_cid_registry=cid_registry,
                )
        self.assertEqual(1, authority.recovery_calls)

    def test_persistent_staging_root_is_rejected(self):
        with self.assertRaisesRegex(HostBackendError, "volatile /run/jarvis-host"):
            _require_volatile_staging_root("/srv/jarvis-host/staging")

    def test_runtime_root_itself_is_not_accepted_as_staging_root(self):
        with self.assertRaisesRegex(HostBackendError, "dedicated child"):
            _require_volatile_staging_root("/run/jarvis-host")


class GuestResponseValidationTests(unittest.TestCase):
    def response(self, payload=b"guest result"):
        return {
            "schema_version": 1,
            "attempt_id": "attempt-123",
            "exit_code": 0,
            "output_bytes": len(payload),
            "output_sha256": hashlib.sha256(payload).hexdigest(),
            "output_b64": base64.b64encode(payload).decode("ascii"),
        }

    def test_accepts_digest_bound_response(self):
        result = validate_guest_response(self.response(), "attempt-123")
        self.assertEqual(result["attempt_id"], "attempt-123")

    def test_rejects_wrong_attempt_and_digest(self):
        result = self.response()
        result["attempt_id"] = "attempt-other"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_sha256"] = "0" * 64
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_noncanonical_schema_and_boolean_numbers(self):
        result = self.response()
        result["extra"] = "unexpected"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["exit_code"] = True
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_bytes"] = True
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_output_above_guest_frame_budget(self):
        result = self.response(b"x" * (64 * 1024 + 1))
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")

    def test_rejects_invalid_base64_and_oversized_output(self):
        result = self.response()
        result["output_b64"] = "%%%not-base64%%%"
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")
        result = self.response()
        result["output_bytes"] = 64 * 1024 * 1024 + 1
        with self.assertRaises(HostBackendError):
            validate_guest_response(result, "attempt-123")


if __name__ == "__main__":
    unittest.main()
