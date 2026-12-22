"""Owner-signed, short-lived execution approval validation.

The verifier callback must check an Ed25519 (or equivalently strong
asymmetric) signature against a pinned owner public key. This module never
trusts an approval merely because it arrived through the app or Worker.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable

from .ledger import AttemptLedger
from .protocol import ProtocolError, _safe_relative_path


_DIGEST = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[0-9a-f]{64,128}$")
_MAX_APPROVAL_LIFETIME_MS = 10 * 60 * 1000
_LIMIT_CAPS = {
    "cpu_millis": 16_000,
    "memory_bytes": 16 * 1024**3,
    "disk_bytes": 10 * 1024**3,
    "pids": 512,
    "wall_clock_ms": 60 * 60 * 1000,
    "output_bytes": 64 * 1024**2,
}
_REQUIRED_FIELDS = {
    "schema_version", "owner_id", "mission_id", "attempt_id", "task_id", "workspace_digest",
    "fencing_token", "command_profile", "allowed_paths", "resource_limits",
    "network_policy", "issued_at_ms", "expires_at_ms", "signing_key_id", "signature",
}


class ApprovalError(ValueError):
    """An owner approval is invalid, expired, replayable, or out of scope."""


def _canonical(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ApprovalError("Approval payload is not canonical JSON.") from exc


def approval_scope_digest(approval: dict[str, Any]) -> str:
    """Digest the authorization scope before workspace binding.

    The detached signature still covers workspace_digest. Excluding that one
    field here breaks the manifest/approval digest cycle: the manifest includes
    this scope digest, while the final owner signature binds the resulting
    workspace digest.
    """
    if not isinstance(approval, dict):
        raise ApprovalError("Approval must be an object.")
    unsigned = {
        key: value for key, value in approval.items()
        if key not in {"signature", "workspace_digest"}
    }
    return hashlib.sha256(_canonical(unsigned)).hexdigest()


def verify_owner_approval(
    approval: dict[str, Any],
    *,
    expected_owner_id: str,
    expected_mission_id: str,
    expected_signing_key_id: str,
    expected_attempt_id: str,
    expected_task_id: str,
    expected_workspace_digest: str,
    expected_fencing_token: str,
    allowed_command_profiles: set[str],
    now_ms: int,
    signature_verifier: Callable[[bytes, str, str], bool] | None,
) -> dict[str, Any]:
    """Verify signature, identity, expiry, path scope and resource ceilings."""
    if not isinstance(approval, dict) or set(approval) != _REQUIRED_FIELDS:
        raise ApprovalError("Approval has missing, unknown, or unsupported fields.")
    if isinstance(approval.get("schema_version"), bool) or approval.get("schema_version") != 1:
        raise ApprovalError("Unsupported approval schema version.")
    if signature_verifier is None or not callable(signature_verifier):
        raise ApprovalError("A pinned owner-signature verifier is required.")

    signature = approval.get("signature")
    key_id = approval.get("signing_key_id")
    if (not isinstance(signature, str) or not signature or len(signature) > 1024
            or key_id != expected_signing_key_id):
        raise ApprovalError("Approval signature or pinned signing key identity is invalid.")
    if signature_verifier(_canonical({k: v for k, v in approval.items() if k != "signature"}),
                           signature, key_id) is not True:
        raise ApprovalError("Owner approval signature verification failed.")

    if approval.get("owner_id") != expected_owner_id:
        raise ApprovalError("Approval owner identity mismatch.")
    if (not isinstance(expected_mission_id, str) or not expected_mission_id
            or approval.get("mission_id") != expected_mission_id):
        raise ApprovalError("Approval mission identity mismatch.")
    if approval.get("attempt_id") != expected_attempt_id:
        raise ApprovalError("Approval attempt identity mismatch.")
    if approval.get("task_id") != expected_task_id:
        raise ApprovalError("Approval task identity mismatch.")
    if (not isinstance(expected_workspace_digest, str) or
            not _DIGEST.fullmatch(expected_workspace_digest) or
            approval.get("workspace_digest") != expected_workspace_digest):
        raise ApprovalError("Approval workspace digest mismatch.")
    if (not isinstance(expected_fencing_token, str) or
            not _TOKEN.fullmatch(expected_fencing_token) or
            approval.get("fencing_token") != expected_fencing_token):
        raise ApprovalError("Approval fencing token mismatch.")

    profile = approval.get("command_profile")
    if not isinstance(profile, str) or profile not in allowed_command_profiles:
        raise ApprovalError("Command profile is not in the host's fixed allowlist.")
    if approval.get("network_policy") != "deny_all":
        raise ApprovalError("Generated-code execution must use deny-all networking.")

    issued = approval.get("issued_at_ms")
    expires = approval.get("expires_at_ms")
    if (isinstance(issued, bool) or not isinstance(issued, int) or
            isinstance(expires, bool) or not isinstance(expires, int) or
            isinstance(now_ms, bool) or not isinstance(now_ms, int) or
            issued < 0 or expires <= issued or now_ms < issued or now_ms >= expires or
            expires - issued > _MAX_APPROVAL_LIFETIME_MS):
        raise ApprovalError("Approval is expired, not yet valid, or exceeds the lifetime cap.")

    paths = approval.get("allowed_paths")
    if not isinstance(paths, list) or not paths or len(paths) > 64:
        raise ApprovalError("Approval must contain a bounded, non-empty path allowlist.")
    normalized_paths = []
    seen_paths = set()
    for item in paths:
        try:
            safe = _safe_relative_path(item)
        except ProtocolError as exc:
            raise ApprovalError("Approval contains an unsafe path.") from exc
        folded = safe.casefold()
        if folded in seen_paths:
            raise ApprovalError("Approval contains duplicate or case-colliding paths.")
        seen_paths.add(folded)
        normalized_paths.append(safe)

    limits = approval.get("resource_limits")
    if not isinstance(limits, dict) or set(limits) != set(_LIMIT_CAPS):
        raise ApprovalError("Approval must specify every exact resource limit.")
    normalized_limits = {}
    for name, cap in _LIMIT_CAPS.items():
        value = limits[name]
        if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > cap:
            raise ApprovalError("Approved resource limit exceeds the host hard cap: " + name)
        normalized_limits[name] = value

    return {
        "owner_id": expected_owner_id,
        "mission_id": expected_mission_id,
        "attempt_id": expected_attempt_id,
        "task_id": expected_task_id,
        "workspace_digest": expected_workspace_digest,
        "fencing_token": expected_fencing_token,
        "approval_scope_digest": approval_scope_digest(approval),
        "command_profile": profile,
        "allowed_paths": normalized_paths,
        "resource_limits": normalized_limits,
        "network_policy": "deny_all",
        "expires_at_ms": expires,
        "signing_key_id": key_id,
    }


def verify_and_register_owner_approval(
    approval: dict[str, Any],
    *,
    ledger: AttemptLedger,
    expected_owner_id: str,
    expected_mission_id: str,
    expected_signing_key_id: str,
    expected_attempt_id: str,
    expected_task_id: str,
    expected_workspace_digest: str,
    expected_fencing_token: str,
    allowed_command_profiles: set[str],
    now_ms: int,
    signature_verifier: Callable[[bytes, str, str], bool] | None,
) -> dict[str, Any]:
    """Verify the exact owner approval before making it claimable in the ledger."""
    verified = verify_owner_approval(
        approval,
        expected_owner_id=expected_owner_id,
        expected_mission_id=expected_mission_id,
        expected_signing_key_id=expected_signing_key_id,
        expected_attempt_id=expected_attempt_id,
        expected_task_id=expected_task_id,
        expected_workspace_digest=expected_workspace_digest,
        expected_fencing_token=expected_fencing_token,
        allowed_command_profiles=allowed_command_profiles,
        now_ms=now_ms,
        signature_verifier=signature_verifier,
    )
    ledger.register_verified_approval(
        attempt_id=verified["attempt_id"],
        task_id=verified["task_id"],
        approval_scope_digest=verified["approval_scope_digest"],
        fencing_token=verified["fencing_token"],
        workspace_digest=verified["workspace_digest"],
    )
    return verified
