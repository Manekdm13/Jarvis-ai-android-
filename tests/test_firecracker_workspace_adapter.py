import unittest

from sandbox.firecracker_host.supervisor import AttemptRequest, AttemptSupervisor, SupervisorError
from sandbox.firecracker_host.workspace_adapter import (
    SupervisorWorkspaceAdapter,
    WorkspaceAdapterError,
)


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


def _request():
    return AttemptRequest(
        attempt_id="attempt-001",
        task_id="specialist-voice",
        approval_scope_digest="a" * 64,
        fencing_token="b" * 64,
        workspace_digest="c" * 64,
        manifest={"schema_version": 1},
        payloads={"scripts/voice.py": b"def transcribe(x): return x"},
        command_profile="python-tests",
        limits={"cpu_millis": 1000},
    )


class SupervisorWorkspaceAdapterTests(unittest.TestCase):
    def setUp(self):
        self.mission = {"id": "mission-001"}
        self.revision = "d" * 40
        self.decoded = {
            "mission_id": "mission-001",
            "base_revision": self.revision,
            "revision": self.revision,
            "checks": ["python_tests"],
            "results": [{"profile": "python-tests", "exit_code": 0, "output": "Ran tests"}],
        }

    def test_only_verified_supervisor_output_reaches_workspace(self):
        supervisor = _VerifiedSupervisor({
            "state": "verified",
            "attempt_id": "attempt-001",
            "output": {"quarantined": True},
            "receipt": {"signature": "signed"},
        })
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
        self.assertEqual({"signature": "signed"}, result["receipt"])
        self.assertEqual(1, len(supervisor.requests))
        self.assertEqual({"quarantined": True}, decoded_inputs[0]["output"])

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

    def test_mismatched_revision_is_rejected(self):
        supervisor = _VerifiedSupervisor({
            "state": "verified", "attempt_id": "attempt-001",
            "output": {"quarantined": True}, "receipt": {"signature": "signed"},
        })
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
