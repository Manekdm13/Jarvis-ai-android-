"""Bridge the self-improvement workspace to the verified host supervisor.

This adapter deliberately does not provision trust, approvals, credentials, or a
host backend. Those must be supplied by a separately qualified service. It
accepts output only after AttemptSupervisor.run has returned VERIFIED and the
host-specific decoder has validated the quarantined output manifest.
"""
from __future__ import annotations

import re
from typing import Any, Callable

from .supervisor import AttemptRequest, AttemptSupervisor


class WorkspaceAdapterError(RuntimeError):
    """The supervisor result could not be safely bound to a workspace mission."""


class SupervisorWorkspaceAdapter:
    """Callable adapter matching configure_secure_validation_executor(...)."""

    def __init__(
        self,
        *,
        supervisor: AttemptSupervisor,
        request_builder: Callable[..., AttemptRequest],
        output_decoder: Callable[..., dict[str, Any]],
    ):
        if not isinstance(supervisor, AttemptSupervisor):
            raise WorkspaceAdapterError("A real AttemptSupervisor instance is required.")
        if not callable(request_builder) or not callable(output_decoder):
            raise WorkspaceAdapterError("Trusted request and quarantined-output adapters are required.")
        self._supervisor = supervisor
        self._request_builder = request_builder
        self._output_decoder = output_decoder

    def __call__(
        self, *, target, mission: dict[str, Any], checks: list[str],
        profiles: list[str], base_revision: str,
    ) -> dict[str, Any]:
        if not isinstance(mission, dict) or not isinstance(mission.get("id"), str):
            raise WorkspaceAdapterError("A stable workspace mission identity is required.")
        if not isinstance(base_revision, str) or len(base_revision) != 40:
            raise WorkspaceAdapterError("A full source revision is required.")
        if checks != ["python_tests"] or profiles != ["python-tests"]:
            raise WorkspaceAdapterError("Only the currently fixed Python test profile is supported.")
        request = self._request_builder(
            target=target, mission=dict(mission), checks=list(checks),
            profiles=list(profiles), base_revision=base_revision,
        )
        if not isinstance(request, AttemptRequest):
            raise WorkspaceAdapterError("Trusted request builder did not return AttemptRequest.")
        if not isinstance(request.attempt_id, str) or not re.fullmatch(
            r"[a-z0-9][a-z0-9-]{0,47}", request.attempt_id
        ):
            raise WorkspaceAdapterError("Supervisor request has no valid attempt identity.")
        if not isinstance(request.task_id, str) or not request.task_id:
            raise WorkspaceAdapterError("Supervisor request has no stable task identity.")
        if request.command_profile != "python-tests":
            raise WorkspaceAdapterError("Supervisor request command profile does not match the fixed Python guest.")
        if (not isinstance(request.workspace_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", request.workspace_digest)
                or not isinstance(request.manifest, dict)
                or request.manifest.get("workspace_digest") != request.workspace_digest):
            raise WorkspaceAdapterError("Supervisor request does not bind the exact staged workspace manifest.")
        try:
            verified = self._supervisor.run(request)
        except Exception as exc:
            # Claim failures may occur before AttemptSupervisor enters its
            # teardown lifecycle. Surface every such failure as a blocked
            # validation; never retry through a local executor.
            raise WorkspaceAdapterError(
                "Firecracker supervisor rejected or quarantined the attempt."
            ) from exc
        if not isinstance(verified, dict) or verified.get("state") != "verified":
            raise WorkspaceAdapterError("Supervisor did not return a verified attempt.")
        if verified.get("attempt_id") != request.attempt_id:
            raise WorkspaceAdapterError("Supervisor result attempt identity mismatch.")
        receipt = verified.get("receipt")
        output = verified.get("output")
        if not isinstance(receipt, dict) or not receipt or not isinstance(output, dict):
            raise WorkspaceAdapterError("Verified attempt lacks a signed receipt or quarantined output.")
        if receipt.get("workspace_digest") != request.workspace_digest:
            raise WorkspaceAdapterError("Signed supervisor receipt is not bound to the staged workspace digest.")
        decoded = self._output_decoder(
            output=output, request=request, mission=dict(mission),
            checks=list(checks), profiles=list(profiles), base_revision=base_revision,
        )
        if not isinstance(decoded, dict):
            raise WorkspaceAdapterError("Quarantined output decoder returned no structured evidence.")
        required = {"mission_id", "base_revision", "revision", "checks", "results"}
        if set(decoded) != required:
            raise WorkspaceAdapterError("Decoded validation evidence has a non-canonical schema.")
        if (decoded["mission_id"] != mission["id"]
                or decoded["base_revision"] != base_revision
                or decoded["revision"] != base_revision
                or decoded["checks"] != checks):
            raise WorkspaceAdapterError("Decoded validation evidence is not bound to the exact mission revision.")
        return {
            "state": "verified",
            "attempt_id": request.attempt_id,
            "mission_id": decoded["mission_id"],
            "base_revision": decoded["base_revision"],
            "revision": decoded["revision"],
            "checks": decoded["checks"],
            "results": decoded["results"],
            "workspace_digest": request.workspace_digest,
            "receipt": receipt,
        }
