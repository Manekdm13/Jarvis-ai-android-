"""Bridge the self-improvement workspace to the verified host supervisor.

This adapter deliberately does not provision trust, approvals, credentials, or a
host backend. Those must be supplied by a separately qualified service. It
accepts output only after AttemptSupervisor.run has returned VERIFIED and the
host-specific decoder has validated the quarantined output manifest.
"""
from __future__ import annotations

import hashlib
import re
from typing import Any, Callable

from .approval import approval_scope_digest
from .protocol import validate_workspace_manifest
from .supervisor import AttemptRequest, AttemptSupervisor


class WorkspaceAdapterError(RuntimeError):
    """The supervisor result could not be safely bound to a workspace mission."""


class SupervisorWorkspaceAdapter:
    """Callable adapter matching configure_secure_validation_executor(...).

    request_builder must verify the direct owner signature against a pinned
    owner key and register the exact approval in the same one-time ledger used
    by the supervisor backend before returning the AttemptRequest. The adapter
    independently checks the approval/request/manifest binding; the supervisor
    then enforces the registered grant and verifies its signed execution receipt.
    output_decoder must read only the quarantined output artifact and reproduce
    the exact output text whose digest is included in that receipt.
    """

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

    @property
    def supervisor(self) -> AttemptSupervisor:
        """Expose the exact supervisor instance installed by the trusted bootstrap."""
        return self._supervisor

    @property
    def request_builder(self) -> Callable[..., AttemptRequest]:
        """Expose the trusted request builder for bootstrap identity checks."""
        return self._request_builder

    def __call__(
        self, *, target, mission: dict[str, Any], checks: list[str],
        profiles: list[str], base_revision: str,
    ) -> dict[str, Any]:
        if not isinstance(mission, dict) or not isinstance(mission.get("id"), str):
            raise WorkspaceAdapterError("A stable workspace mission identity is required.")
        if not isinstance(base_revision, str) or len(base_revision) != 40:
            raise WorkspaceAdapterError("A full source revision is required.")
        profile_to_check = {"python-tests": "python_tests", "python-compile": "python_compile", "worker-specialists": "worker_specialist_tests"}
        if (len(checks) != 1 or len(profiles) != 1
                or profile_to_check.get(profiles[0]) != checks[0]):
            raise WorkspaceAdapterError("Requested check does not map to one qualified fixed guest profile.")
        approval = mission.get("execution_approval")
        if not isinstance(approval, dict):
            raise WorkspaceAdapterError("A direct owner-signed execution approval is required.")
        approval_fields = {
            "owner_id", "mission_id", "attempt_id", "task_id", "workspace_digest",
            "fencing_token", "command_profile", "allowed_paths",
            "resource_limits", "signing_key_id", "signature",
        }
        if not approval_fields.issubset(approval):
            raise WorkspaceAdapterError("Owner execution approval is incomplete.")
        if approval.get("mission_id") != mission["id"]:
            raise WorkspaceAdapterError("Owner execution approval is bound to a different mission.")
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
        if request.command_profile != profiles[0]:
            raise WorkspaceAdapterError("Supervisor request command profile does not match the requested fixed guest profile.")
        if (not isinstance(request.workspace_digest, str)
                or not re.fullmatch(r"[0-9a-f]{64}", request.workspace_digest)
                or not isinstance(request.manifest, dict)
                or request.manifest.get("workspace_digest") != request.workspace_digest):
            raise WorkspaceAdapterError("Supervisor request does not bind the exact staged workspace manifest.")
        try:
            expected_scope = approval_scope_digest(approval)
        except Exception as exc:
            raise WorkspaceAdapterError("Owner approval scope digest is invalid.") from exc
        try:
            validated_manifest = validate_workspace_manifest(
                request.manifest,
                expected_attempt_id=request.attempt_id,
                expected_task_id=request.task_id,
                expected_approval_scope_digest=expected_scope,
                expected_fencing_token=request.fencing_token,
                allowed_paths=approval["allowed_paths"],
                max_total_bytes=request.limits["disk_bytes"],
            )
        except Exception as exc:
            raise WorkspaceAdapterError(
                "Supervisor request workspace manifest failed canonical owner-scope validation."
            ) from exc
        if validated_manifest["workspace_digest"] != request.workspace_digest:
            raise WorkspaceAdapterError("Validated workspace manifest digest differs from the supervisor request.")
        if (
            approval["attempt_id"] != request.attempt_id
            or approval["task_id"] != request.task_id
            or approval["workspace_digest"] != request.workspace_digest
            or approval["fencing_token"] != request.fencing_token
            or approval["command_profile"] != request.command_profile
            or expected_scope != request.approval_scope_digest
            or request.manifest.get("attempt_id") != request.attempt_id
            or request.manifest.get("task_id") != request.task_id
            or request.manifest.get("approval_scope_digest") != request.approval_scope_digest
            or request.manifest.get("fencing_token") != request.fencing_token
            or not isinstance(approval["allowed_paths"], list)
            or not approval["allowed_paths"]
            or request.allowed_paths != approval["allowed_paths"]
            or request.limits != approval["resource_limits"]
            or not isinstance(approval["resource_limits"], dict)
            or request.limits != approval["resource_limits"]
            or not isinstance(approval["signature"], str) or not approval["signature"]
            or not isinstance(approval["signing_key_id"], str) or not approval["signing_key_id"]
        ):
            raise WorkspaceAdapterError("Owner approval, manifest, and supervisor request identities do not match.")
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
        receipt_fields = (
            "attempt_id", "task_id", "approval_scope_digest", "workspace_digest",
            "fencing_token", "output_digest", "exit_code", "checks",
            "signing_key_id", "signature",
        )
        if any(field not in receipt for field in receipt_fields):
            raise WorkspaceAdapterError("Signed receipt is missing a required request or output binding.")
        output_fields = (
            "attempt_id", "task_id", "workspace_digest", "output_sha256",
            "exit_code", "command_profile", "output_text",
        )
        if any(field not in output for field in output_fields):
            raise WorkspaceAdapterError("Quarantined output manifest is missing a required identity or digest.")
        if (
            receipt["attempt_id"] != request.attempt_id
            or receipt["task_id"] != request.task_id
            or receipt["approval_scope_digest"] != request.approval_scope_digest
            or receipt["workspace_digest"] != request.workspace_digest
            or receipt["fencing_token"] != request.fencing_token
            or output["attempt_id"] != request.attempt_id
            or output["task_id"] != request.task_id
            or output["workspace_digest"] != request.workspace_digest
            or output["command_profile"] != request.command_profile
            or not isinstance(output["output_sha256"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", output["output_sha256"])
            or not isinstance(output["output_text"], str)
            or hashlib.sha256(output["output_text"].encode("utf-8")).hexdigest() != output["output_sha256"]
            or not isinstance(receipt["output_digest"], str)
            or not re.fullmatch(r"[0-9a-f]{64}", receipt["output_digest"])
            or receipt["output_digest"] != output["output_sha256"]
            or isinstance(output["exit_code"], bool)
            or not isinstance(output["exit_code"], int)
            or not 0 <= output["exit_code"] <= 255
            or isinstance(receipt["exit_code"], bool)
            or not isinstance(receipt["exit_code"], int)
            or receipt["exit_code"] != output["exit_code"]
            or not isinstance(receipt["checks"], dict)
            or receipt["checks"].get(request.command_profile) != "passed"
            or not isinstance(receipt["signature"], str) or not receipt["signature"]
            or not isinstance(receipt["signing_key_id"], str) or not receipt["signing_key_id"]
        ):
            raise WorkspaceAdapterError("Supervisor receipt, quarantined output, and request identities do not match.")
        decoded = self._output_decoder(
            output=output, request=request, mission=dict(mission),
            checks=list(checks), profiles=list(profiles), base_revision=base_revision,
        )
        if not isinstance(decoded, dict):
            raise WorkspaceAdapterError("Quarantined output decoder returned no structured evidence.")
        required = {"mission_id", "base_revision", "revision", "workspace_digest", "checks", "results"}
        if set(decoded) != required:
            raise WorkspaceAdapterError("Decoded validation evidence has a non-canonical schema.")
        decoded_results = decoded["results"]
        if not isinstance(decoded_results, list) or len(decoded_results) != 1:
            raise WorkspaceAdapterError("Decoded output must contain exactly one fixed-profile result.")
        result_entry = decoded_results[0]
        if (not isinstance(result_entry, dict)
                or result_entry.get("profile") != request.command_profile
                or result_entry.get("check") != checks[0]
                or result_entry.get("exit_code") != output["exit_code"]
                or not isinstance(result_entry.get("output"), str)
                or result_entry.get("output") != output["output_text"]):
            raise WorkspaceAdapterError("Decoded result does not match the signed guest output manifest.")
        if (decoded["mission_id"] != mission["id"]
                or decoded["base_revision"] != base_revision
                or decoded["revision"] != base_revision
                or decoded["workspace_digest"] != request.workspace_digest
                or decoded["checks"] != checks):
            raise WorkspaceAdapterError("Decoded validation evidence is not bound to the exact mission revision and staged workspace.")
        if receipt.get("workspace_digest") != request.workspace_digest:
            raise WorkspaceAdapterError("Signed supervisor receipt is not bound to the exact staged workspace digest.")
        return {
            "state": "verified",
            "attempt_id": request.attempt_id,
            "mission_id": decoded["mission_id"],
            "base_revision": decoded["base_revision"],
            "revision": decoded["revision"],
            "workspace_digest": request.workspace_digest,
            # Carry the exact file hashes from the manifest covered by the signed
            # receipt. Downstream capability packaging must consume these hashes,
            # never trust a second, post-validation workspace read by filename alone.
            "workspace_manifest": request.manifest,
            "checks": decoded["checks"],
            "results": decoded["results"],
            "receipt": receipt,
        }
