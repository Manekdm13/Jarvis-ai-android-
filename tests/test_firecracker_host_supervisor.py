import unittest

from sandbox.firecracker_host.supervisor import (
    AttemptRequest,
    AttemptState,
    AttemptSupervisor,
    SupervisorError,
    TeardownEvidence,
)


class FakeBackend:
    def __init__(self, *, fail_at=None, teardown_ok=True):
        self.fail_at = fail_at
        self.teardown_ok = teardown_ok
        self.calls = []
        self.signed = False
        self.quarantined = False

    def _call(self, name, result=None):
        self.calls.append(name)
        if self.fail_at == name:
            raise RuntimeError("injected backend failure")
        return result

    def claim_attempt(self, request):
        self._call("claim")

    def stage_workspace(self, request):
        return self._call("stage", "/private/attempt")

    def create_resource_boundary(self, request, staged_path):
        return self._call("confine", "boundary-1")

    def launch_firecracker(self, request, staged_path, boundary_id):
        return self._call("launch", "vm-1")

    def await_guest_completion(self, request, vm_id):
        return self._call("guest", {"exit_code": 0})

    def quarantine_outputs(self, request, output):
        return self._call("outputs", {"files": []})

    def terminate_attempt(self, request, vm_id, boundary_id):
        self._call("terminate")

    def independently_observe_teardown(self, request):
        self._call("observe")
        return TeardownEvidence(
            vm_process_absent=self.teardown_ok,
            cgroup_empty=self.teardown_ok,
            process_tree_empty=self.teardown_ok,
            network_namespace_removed=self.teardown_ok,
            tap_device_removed=self.teardown_ok,
            writable_mounts_absent=self.teardown_ok,
            observer_id="host-observer-1",
            observed_attempt_id=request.attempt_id,
        )

    def sign_execution_receipt(self, request, output, evidence):
        self._call("sign")
        self.signed = True
        return {"signature": "test-only"}

    def verify_execution_receipt(self, request, receipt):
        return self._call("verify_receipt", True)

    def quarantine_attempt(self, request, reason):
        self._call("quarantine")
        self.quarantined = True


def request():
    return AttemptRequest(
        attempt_id="attempt-1",
        task_id="task-1",
        approval_scope_digest="a" * 64,
        fencing_token="b" * 64,
        workspace_digest="c" * 64,
        manifest={},
        allowed_paths=["scripts"],
        payloads={},
        command_profile="unit-test-profile",
        limits={
            "cpu_millis": 1000,
            "memory_bytes": 512 * 1024 * 1024,
            "disk_bytes": 1024 * 1024 * 1024,
            "pids": 32,
            "wall_clock_ms": 60_000,
            "output_bytes": 65_536,
        },
    )


class FirecrackerSupervisorCoreTests(unittest.TestCase):
    def test_success_requires_independent_teardown_before_signing(self):
        backend = FakeBackend()
        supervisor = AttemptSupervisor(backend)

        result = supervisor.run(request())

        self.assertEqual(result["state"], AttemptState.VERIFIED.value)
        self.assertEqual("attempt-1", result["attempt_id"])
        self.assertEqual({"files": []}, result["output"])
        self.assertEqual({"signature": "test-only"}, result["receipt"])
        self.assertLess(backend.calls.index("observe"), backend.calls.index("sign"))
        self.assertLess(backend.calls.index("sign"), backend.calls.index("verify_receipt"))
        self.assertEqual(supervisor.history[-1], AttemptState.VERIFIED.value)
        self.assertFalse(backend.quarantined)

    def test_incomplete_teardown_never_signs_and_quarantines(self):
        backend = FakeBackend(teardown_ok=False)
        supervisor = AttemptSupervisor(backend)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            supervisor.run(request())

        self.assertFalse(backend.signed)
        self.assertTrue(backend.quarantined)
        self.assertEqual(supervisor.state, AttemptState.QUARANTINED)

    def test_launch_failure_still_attempts_teardown_and_never_signs(self):
        backend = FakeBackend(fail_at="launch")
        supervisor = AttemptSupervisor(backend)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            supervisor.run(request())

        self.assertIn("terminate", backend.calls)
        self.assertIn("observe", backend.calls)
        self.assertFalse(backend.signed)
        self.assertTrue(backend.quarantined)

    def test_unqualified_observer_cannot_authorize_success(self):
        backend = FakeBackend()
        original = backend.independently_observe_teardown

        def unqualified(req):
            evidence = original(req)
            return TeardownEvidence(
                vm_process_absent=True,
                cgroup_empty=True,
                process_tree_empty=True,
                network_namespace_removed=True,
                tap_device_removed=True,
                writable_mounts_absent=True,
                observer_id="host-observer-unqualified",
                observed_attempt_id=req.attempt_id,
            )

        backend.independently_observe_teardown = unqualified
        supervisor = AttemptSupervisor(backend)
        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            supervisor.run(request())
        self.assertFalse(backend.signed)
        self.assertTrue(backend.quarantined)

    def test_mismatched_observer_attempt_is_rejected(self):
        backend = FakeBackend()
        original = backend.independently_observe_teardown

        def mismatched(req):
            evidence = original(req)
            return TeardownEvidence(
                vm_process_absent=True,
                cgroup_empty=True,
                process_tree_empty=True,
                network_namespace_removed=True,
                tap_device_removed=True,
                writable_mounts_absent=True,
                observer_id="host-observer-1",
                observed_attempt_id="different-attempt",
            )

        backend.independently_observe_teardown = mismatched
        supervisor = AttemptSupervisor(backend)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            supervisor.run(request())

        self.assertFalse(backend.signed)
        self.assertTrue(backend.quarantined)

    def test_invalid_signed_receipt_never_marks_attempt_verified(self):
        backend = FakeBackend()
        backend.verify_execution_receipt = lambda request, receipt: False
        supervisor = AttemptSupervisor(backend)

        with self.assertRaisesRegex(SupervisorError, "quarantined"):
            supervisor.run(request())

        self.assertTrue(backend.quarantined)
        self.assertEqual(supervisor.state, AttemptState.QUARANTINED)


if __name__ == "__main__":
    unittest.main()
