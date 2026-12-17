"""Fail-closed orchestration core for a dedicated Firecracker host.

This module is intentionally not a provider adapter. It never shells out, opens
Firecracker sockets, or executes guest code itself. A production backend must
implement HostBackend with real Linux primitives and pass independent host
qualification before it can be wired into the service.
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Protocol


class SupervisorError(RuntimeError):
    """A host-side attempt could not complete safely."""


class AttemptState(str, Enum):
    RECEIVED = "received"
    CLAIMED = "claimed"
    STAGED = "staged"
    CONFINED = "confined"
    RUNNING = "running"
    OUTPUT_QUARANTINED = "output_quarantined"
    TEARDOWN_PENDING = "teardown_pending"
    VERIFIED = "verified"
    QUARANTINED = "quarantined"


_ALLOWED = {
    AttemptState.RECEIVED: {AttemptState.CLAIMED, AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.CLAIMED: {AttemptState.STAGED, AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.STAGED: {AttemptState.CONFINED, AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.CONFINED: {AttemptState.RUNNING, AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.RUNNING: {AttemptState.OUTPUT_QUARANTINED, AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.OUTPUT_QUARANTINED: {AttemptState.TEARDOWN_PENDING, AttemptState.QUARANTINED},
    AttemptState.TEARDOWN_PENDING: {AttemptState.VERIFIED, AttemptState.QUARANTINED},
    AttemptState.VERIFIED: set(),
    AttemptState.QUARANTINED: set(),
}


@dataclass(frozen=True)
class AttemptRequest:
    attempt_id: str
    task_id: str
    approval_scope_digest: str
    fencing_token: str
    workspace_digest: str
    manifest: dict[str, Any]
    allowed_paths: list[str]
    payloads: dict[str, bytes]
    command_profile: str
    limits: dict[str, int]


@dataclass(frozen=True)
class TeardownEvidence:
    vm_process_absent: bool
    cgroup_empty: bool
    process_tree_empty: bool
    network_namespace_removed: bool
    tap_device_removed: bool
    writable_mounts_absent: bool
    observer_id: str
    observed_attempt_id: str

    def complete(self, attempt_id: str) -> bool:
        flags = (
            self.vm_process_absent,
            self.cgroup_empty,
            self.process_tree_empty,
            self.network_namespace_removed,
            self.tap_device_removed,
            self.writable_mounts_absent,
        )
        return all(flag is True for flag in flags) and bool(self.observer_id) and self.observed_attempt_id == attempt_id


class HostBackend(Protocol):
    """Trusted host adapter. Implementations must be independently qualified."""

    def claim_attempt(self, request: AttemptRequest) -> None: ...
    def stage_workspace(self, request: AttemptRequest) -> str: ...
    def create_resource_boundary(self, request: AttemptRequest, staged_path: str) -> str: ...
    def launch_firecracker(self, request: AttemptRequest, staged_path: str, boundary_id: str) -> str: ...
    def await_guest_completion(self, request: AttemptRequest, vm_id: str) -> dict[str, Any]: ...
    def quarantine_outputs(self, request: AttemptRequest, output: dict[str, Any]) -> dict[str, Any]: ...
    def terminate_attempt(self, request: AttemptRequest, vm_id: str | None, boundary_id: str | None) -> None: ...
    def independently_observe_teardown(self, request: AttemptRequest) -> TeardownEvidence: ...
    def sign_execution_receipt(self, request: AttemptRequest, output: dict[str, Any], evidence: TeardownEvidence) -> dict[str, Any]: ...
    def verify_execution_receipt(self, request: AttemptRequest, receipt: dict[str, Any]) -> bool: ...
    def quarantine_attempt(self, request: AttemptRequest, reason: str) -> None: ...


class AttemptSupervisor:
    """Orchestrate a single attempt; success is impossible without external proof."""

    def __init__(self, backend: HostBackend):
        self._backend = backend
        self.state = AttemptState.RECEIVED
        self.history = [self.state.value]

    def _move(self, next_state: AttemptState) -> None:
        if next_state not in _ALLOWED[self.state]:
            raise SupervisorError(f"illegal attempt transition: {self.state.value} -> {next_state.value}")
        self.state = next_state
        self.history.append(next_state.value)

    def run(self, request: AttemptRequest) -> dict[str, Any]:
        vm_id: str | None = None
        boundary_id: str | None = None
        output: dict[str, Any] | None = None
        primary_error: Exception | None = None
        # Claiming is deliberately outside the resource lifecycle: a rejected or
        # replayed approval has created no VM/cgroup/netns resources to tear down.
        self._backend.claim_attempt(request)
        self._move(AttemptState.CLAIMED)
        try:
            staged_path = self._backend.stage_workspace(request)
            if not staged_path:
                raise SupervisorError("backend returned no staged workspace identity")
            self._move(AttemptState.STAGED)

            boundary_id = self._backend.create_resource_boundary(request, staged_path)
            if not boundary_id:
                raise SupervisorError("backend returned no enforced resource boundary")
            self._move(AttemptState.CONFINED)

            vm_id = self._backend.launch_firecracker(request, staged_path, boundary_id)
            if not vm_id:
                raise SupervisorError("backend returned no Firecracker VM identity")
            self._move(AttemptState.RUNNING)

            guest_output = self._backend.await_guest_completion(request, vm_id)
            output = self._backend.quarantine_outputs(request, guest_output)
            if not isinstance(output, dict):
                raise SupervisorError("backend did not return a quarantined output manifest")
            self._move(AttemptState.OUTPUT_QUARANTINED)
        except Exception as exc:
            primary_error = exc

        # Teardown is attempted even after a failed launch or guest operation.
        if self.state not in (AttemptState.VERIFIED, AttemptState.QUARANTINED):
            if self.state != AttemptState.QUARANTINED:
                self._move(AttemptState.TEARDOWN_PENDING)
            try:
                self._backend.terminate_attempt(request, vm_id, boundary_id)
                evidence = self._backend.independently_observe_teardown(request)
                if (not evidence.complete(request.attempt_id)
                        or evidence.observer_id in ("", "host-observer-unqualified")):
                    raise SupervisorError("independent teardown evidence is incomplete, mismatched, or unqualified")
                if primary_error is not None or output is None:
                    raise SupervisorError("attempt failed before producing verified output") from primary_error
                receipt = self._backend.sign_execution_receipt(request, output, evidence)
                if not isinstance(receipt, dict) or not receipt:
                    raise SupervisorError("backend did not produce a signed execution receipt")
                if self._backend.verify_execution_receipt(request, receipt) is not True:
                    raise SupervisorError("signed execution receipt failed pinned-key verification")
                self._move(AttemptState.VERIFIED)
                # Release the quarantined result only after independent teardown
                # proof and pinned-key receipt verification. Callers need this
                # manifest to bind test outcomes to the signed attempt; exposing
                # it earlier would let unverified guest output escape the supervisor.
                return {
                    "state": self.state.value,
                    "attempt_id": request.attempt_id,
                    "output": output,
                    "receipt": receipt,
                    "history": list(self.history),
                }
            except Exception as teardown_error:
                reason = f"{type(teardown_error).__name__}: {teardown_error}"
                try:
                    self._backend.quarantine_attempt(request, reason)
                finally:
                    if self.state != AttemptState.QUARANTINED:
                        self._move(AttemptState.QUARANTINED)
                raise SupervisorError("attempt quarantined; no success receipt issued") from teardown_error

        raise SupervisorError("attempt terminated without a verified receipt") from primary_error
