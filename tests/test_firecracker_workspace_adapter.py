import hashlib
from dataclasses import replace
import importlib.util
import unittest
from pathlib import Path

from sandbox.firecracker_host.supervisor import AttemptRequest, AttemptSupervisor, SupervisorError
from sandbox.firecracker_host.approval import approval_scope_digest
from sandbox.firecracker_host.protocol import workspace_manifest_digest
from sandbox.firecracker_host.workspace_adapter import (
    SupervisorWorkspaceAdapter,
    WorkspaceAdapterError,
)

ROOT = Path(__file__).resolve().parents[1]
SPEC = importlib.util.spec_from_file_location(
    "jarvis_workspace_adapter_integration_test",
    ROOT / "scripts" / "jarvis_self_improvement_workspace.py",
)
workspace = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(workspace)


class _Backend:
    pass


class _VerifiedSupervisor(AttemptSupervisor):
    def __init__(self, result=None, error=None):
        super().__init__(_Backend())
        self.result = result
        self.error = error
        self.requests = []

    def run(self, request):
        self.requests.append(request)
        if self.error:
            raise self.error
        return self.result


def _approval():
    return {
        "schema_version": 1,
        "owner_id": "owner-1",
        "mission_id": "mission-001",
        "attempt_id": "attempt-001",
        "task_id": "specialist-voice",
        "workspace_digest": "c" * 64,
        "fencing_token": "b" * 64,
        "command_profile": "python-tests",
        "allowed_paths": ["scripts", "tests"],
        "resource_limits": {
            "cpu_millis": 1000,
            "memory_bytes": 512 * 1024 * 1024,
            "disk_bytes": 1024 * 1024 * 1024,
            "pids": 32,
            "wall_clock_ms": 60000,
            "output_bytes": 65536,
        },
        "network_policy": "deny_all",
        "issued_at_ms": 1000,
        "expires_at_ms": 2000,
        "signing_key_id": "owner-key-1",
        "signature": "owner-signed-grant",
    }


def _mission(profile="python-tests"):
    approval = _approval()
    approval["command_profile"] = profile
    approval["workspace_digest"] = _request(profile).workspace_digest
    return {"id": "mission-001", "execution_approval": approval}


def _request(profile="python-tests"):
    approval = _approval()
    approval["command_profile"] = profile
    scope = approval_scope_digest(approval)
    payloads = {
        "scripts/voice.py": b"def transcribe(x): return x",
        "tests/test_voice.py": b"def test_transcribe(): assert True",
    }
    manifest = {
        "schema_version": 1,
        "attempt_id": approval["attempt_id"],
        "task_id": approval["task_id"],
        "approval_scope_digest": scope,
        "fencing_token": approval["fencing_token"],
        "files": [
            {"path": path, "size": len(payload), "sha256": hashlib.sha256(payload).hexdigest(), "mode": 0o644}
            for path, payload in sorted(payloads.items())
        ],
    }
    manifest["workspace_digest"] = workspace_manifest_digest(manifest)
    approval["workspace_digest"] = manifest["workspace_digest"]
    return AttemptRequest(
        attempt_id=approval["attempt_id"],
        task_id=approval["task_id"],
        approval_scope_digest=scope,
        fencing_token=approval["fencing_token"],
        workspace_digest=manifest["workspace_digest"],
        manifest=manifest,
        allowed_paths=list(approval["allowed_paths"]),
        payloads=payloads,
        command_profile=approval["command_profile"],
        limits={
            "cpu_millis": 1000,
            "memory_bytes": 512 * 1024 * 1024,
            "disk_bytes": 1024 * 1024 * 1024,
            "pids": 32,
            "wall_clock_ms": 60_000,
            "output_bytes": 65_536,
        },
    )

def _verified_result():
    request = _request()
    output = {
        "attempt_id": request.attempt_id,
        "task_id": request.task_id,
        "workspace_digest": request.workspace_digest,
        "output_sha256": hashlib.sha256(b"Ran tests").hexdigest(),
        "exit_code": 0,
        "command_profile": request.command_profile,
        "output_text": "Ran tests",
        "quarantined": True,
    }
    receipt = {
        "attempt_id": request.attempt_id,
        "task_id": request.task_id,
        "approval_scope_digest": request.approval_scope_digest,
        "workspace_digest": request.workspace_digest,
        "fencing_token": request.fencing_token,
        "output_digest": output["output_sha256"],
        "exit_code": 0,
        "checks": {"python-tests": "passed"},
        "signing_key_id": "host-key-1",
        "signature": "signed-receipt",
    }
    return {"state": "verified", "attempt_id": request.attempt_id,
            "output": output, "receipt": receipt}


class SupervisorWorkspaceAdapterTests(unittest.TestCase):
    def setUp(self):
        self.mission = _mission()
        self.request = _request()
        self.revision = "d" * 40
        self.decoded = {
            "mission_id": "mission-001",
            "base_revision": self.revision,
            "revision": self.revision,
            "workspace_digest": self.request.workspace_digest,
            "checks": ["python_tests"],
            "results": [{"check": "python_tests", "profile": "python-tests", "exit_code": 0, "output": "Ran tests"}],
        }

    def test_only_verified_supervisor_output_reaches_workspace(self):
        supervisor = _VerifiedSupervisor(_verified_result())
        decoded_inputs = []
        def decode(**kwargs):
            decoded_inputs.append(kwargs)
            return self.decoded
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=decode,
        )
        result = adapter(
            target="/workspace", mission=self.mission,
            checks=["python_tests"], profiles=["python-tests"],
            base_revision=self.revision,
        )
        self.assertEqual("verified", result["state"])
        self.assertEqual("attempt-001", result["attempt_id"])
        self.assertEqual("signed-receipt", result["receipt"]["signature"])
        self.assertEqual(1, len(supervisor.requests))
        self.assertTrue(decoded_inputs[0]["output"]["quarantined"])
        self.assertEqual("Ran tests", decoded_inputs[0]["output"]["output_text"])
        self.assertEqual(self.request.workspace_digest, decoded_inputs[0]["output"]["workspace_digest"])
        self.assertEqual(self.request.manifest, result["workspace_manifest"])

    def test_noncanonical_request_manifest_is_rejected_before_supervisor_dispatch(self):
        request = _request()
        tampered_manifest = dict(request.manifest)
        tampered_manifest["files"] = [
            dict(request.manifest["files"][0], sha256="f" * 64),
            request.manifest["files"][1],
        ]
        malformed_request = replace(request, manifest=tampered_manifest)
        supervisor = _VerifiedSupervisor(_verified_result())
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: malformed_request,
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaisesRegex(
            WorkspaceAdapterError, "canonical owner-scope validation"
        ):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)

    def test_receipt_for_a_different_workspace_snapshot_is_rejected(self):
        supervisor = _VerifiedSupervisor({
            "state": "verified", "attempt_id": "attempt-001",
            "output": {"quarantined": True},
            "receipt": {"signature": "signed", "workspace_digest": "f" * 64},
        })
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )

    def test_supervisor_failure_never_reaches_decoder(self):
        supervisor = _VerifiedSupervisor(error=SupervisorError("quarantined"))
        called = []
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: called.append(True),
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], called)

    def test_receipt_output_digest_mismatch_is_rejected_before_decoder(self):
        verified = _verified_result()
        verified["output"]["output_sha256"] = "f" * 64
        supervisor = _VerifiedSupervisor(verified)
        called = []
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: called.append(True),
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], called)

    def test_decoder_cannot_substitute_quarantined_output_text(self):
        supervisor = _VerifiedSupervisor(_verified_result())
        decoded = dict(self.decoded)
        decoded["results"] = [{
            "profile": "python-tests", "exit_code": 0, "output": "invented success",
        }]
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )

    def test_owner_approved_worker_specialist_profile_is_supported(self):
        mission = _mission("worker-specialists")
        request = _request("worker-specialists")
        output_text = "Worker specialist mission: 3 steps passed"
        output = {
            "attempt_id": request.attempt_id, "task_id": request.task_id,
            "workspace_digest": request.workspace_digest,
            "output_sha256": hashlib.sha256(output_text.encode()).hexdigest(),
            "exit_code": 0, "command_profile": "worker-specialists",
            "output_text": output_text, "quarantined": True,
        }
        receipt = {
            "attempt_id": request.attempt_id, "task_id": request.task_id,
            "approval_scope_digest": request.approval_scope_digest,
            "workspace_digest": request.workspace_digest,
            "fencing_token": request.fencing_token,
            "output_digest": output["output_sha256"], "exit_code": 0,
            "checks": {"worker-specialists": "passed"},
            "signing_key_id": "host-key-1", "signature": "signed-receipt",
        }
        decoded = {
            "mission_id": "mission-001", "base_revision": self.revision,
            "revision": self.revision, "workspace_digest": request.workspace_digest,
            "checks": ["worker_specialist_tests"],
            "results": [{"check": "worker_specialist_tests", "profile": "worker-specialists",
                         "exit_code": 0, "output": output_text}],
        }
        supervisor = _VerifiedSupervisor({
            "state": "verified", "attempt_id": request.attempt_id,
            "output": output, "receipt": receipt,
        })
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor, request_builder=lambda **kwargs: request,
            output_decoder=lambda **kwargs: decoded,
        )
        result = adapter(
            target="/workspace", mission=mission, checks=["worker_specialist_tests"],
            profiles=["worker-specialists"], base_revision=self.revision,
        )
        self.assertEqual("verified", result["state"])
        self.assertEqual("worker-specialists", supervisor.requests[0].command_profile)

    def test_mismatched_revision_is_rejected(self):
        supervisor = _VerifiedSupervisor(_verified_result())
        decoded = dict(self.decoded, revision="e" * 40)
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )

    def test_owner_approved_python_compile_profile_is_supported(self):
        mission = _mission("python-compile")
        request = _request("python-compile")
        output_text = "Listing '/workspace'..."
        output = {
            "attempt_id": request.attempt_id, "task_id": request.task_id,
            "workspace_digest": request.workspace_digest,
            "output_sha256": hashlib.sha256(output_text.encode()).hexdigest(),
            "exit_code": 0, "command_profile": "python-compile",
            "output_text": output_text, "quarantined": True,
        }
        receipt = {
            "attempt_id": request.attempt_id, "task_id": request.task_id,
            "approval_scope_digest": request.approval_scope_digest,
            "workspace_digest": request.workspace_digest,
            "fencing_token": request.fencing_token,
            "output_digest": output["output_sha256"], "exit_code": 0,
            "checks": {"python-compile": "passed"},
            "signing_key_id": "host-key-1", "signature": "signed-receipt",
        }
        decoded = {
            "mission_id": "mission-001", "base_revision": self.revision,
            "revision": self.revision, "workspace_digest": request.workspace_digest,
            "checks": ["python_compile"],
            "results": [{"check": "python_compile", "profile": "python-compile",
                         "exit_code": 0, "output": output_text}],
        }
        supervisor = _VerifiedSupervisor({
            "state": "verified", "attempt_id": request.attempt_id,
            "output": output, "receipt": receipt,
        })
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor, request_builder=lambda **kwargs: request,
            output_decoder=lambda **kwargs: decoded,
        )
        result = adapter(
            target="/workspace", mission=mission, checks=["python_compile"],
            profiles=["python-compile"], base_revision=self.revision,
        )
        self.assertEqual("verified", result["state"])
        self.assertEqual("python-compile", supervisor.requests[0].command_profile)

    def test_workspace_startup_helper_installs_the_supervisor_adapter(self):
        supervisor = _VerifiedSupervisor({
            "state": "verified", "attempt_id": "attempt-001",
            "output": {"quarantined": True}, "receipt": {"signature": "signed", "workspace_digest": "c" * 64},
        })
        adapter = workspace.configure_firecracker_supervisor(
            supervisor,
            lambda **kwargs: _request(),
            lambda **kwargs: self.decoded,
        )
        self.assertIsInstance(adapter, SupervisorWorkspaceAdapter)
        self.assertIs(workspace._SECURE_VALIDATION_EXECUTOR, adapter)
        workspace.configure_secure_validation_executor(None)

    def test_request_cannot_widen_owner_approved_resource_limits(self):
        supervisor = _VerifiedSupervisor(_verified_result())
        request = _request()
        widened_limits = dict(request.limits, memory_bytes=request.limits["memory_bytes"] * 2)
        request = replace(request, limits=widened_limits)
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: request,
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=_mission(),
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)

    def test_request_cannot_widen_owner_approved_path_scope(self):
        supervisor = _VerifiedSupervisor(_verified_result())
        request = replace(_request(), allowed_paths=["scripts", "tests", "worker"])
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: request,
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=_mission(),
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)

    def test_missing_owner_approval_is_rejected_before_supervisor(self):
        supervisor = _VerifiedSupervisor()
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission={"id": "mission-001"},
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)

    def test_owner_approval_path_scope_must_match_staged_manifest(self):
        supervisor = _VerifiedSupervisor()
        mission = _mission()
        mission["execution_approval"]["allowed_paths"] = ["scripts"]
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=mission,
                checks=["python_tests"], profiles=["python-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)

    def test_unsupported_profile_is_rejected_before_supervisor(self):
        supervisor = _VerifiedSupervisor()
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=lambda **kwargs: _request(),
            output_decoder=lambda **kwargs: self.decoded,
        )
        with self.assertRaises(WorkspaceAdapterError):
            adapter(
                target="/workspace", mission=self.mission,
                checks=["worker_tests"], profiles=["worker-tests"],
                base_revision=self.revision,
            )
        self.assertEqual([], supervisor.requests)


if __name__ == "__main__":
    unittest.main()
