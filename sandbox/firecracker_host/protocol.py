"""Strict, side-effect-free protocol validation for isolated JARVIS VM attempts.

This module does not start VMs, extract archives, or trust unsigned callbacks.
The host supervisor and Android control plane must independently verify the
receipt signature with a pinned public key before accepting execution evidence.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Callable


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_TOKEN = re.compile(r"^[0-9a-f]{64,128}$")
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_FORBIDDEN_SEGMENTS = {
    ".git", ".ssh", ".aws", ".azure", ".config", ".npm", ".cache", ".env",
    ".npmrc", ".pypirc", ".netrc",
    "secrets", "secret", "credentials", "credential",
}
_FORBIDDEN_NAMES = {
    ".env", ".env.local", ".npmrc", ".pypirc", ".netrc",
    "id_rsa", "id_ed25519", "authorized_keys",
    "google-services.json", "local.properties", "gradle.properties",
    "credentials.json", "service-account.json", "serviceaccount.json",
    "secrets.json", "token.json", "oauth.json",
}
_MAX_FILES = 2_000
_MAX_FILE_BYTES = 8 * 1024 * 1024
_MAX_TOTAL_BYTES = 128 * 1024 * 1024
_MAX_OUTPUT_BYTES = 64 * 1024 * 1024
_MAX_WALL_CLOCK_MS = 60 * 60 * 1000


class ProtocolError(ValueError):
    """A typed staging manifest or execution receipt is invalid."""


def _canonical_json(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(
            value, sort_keys=True, separators=(",", ":"),
            ensure_ascii=False, allow_nan=False,
        ).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ProtocolError("Protocol object is not canonical JSON.") from exc


def _require_digest(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _SHA256.fullmatch(value):
        raise ProtocolError(field + " must be a lowercase SHA-256 digest.")
    return value


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ProtocolError(field + " is not a valid stable identifier.")
    return value


def _safe_relative_path(value: Any) -> str:
    if not isinstance(value, str) or not value or len(value) > 180:
        raise ProtocolError("Manifest path is missing or too long.")
    if (value.startswith("/") or "\\" in value or
            re.match(r"^[A-Za-z]:", value) or
            any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ProtocolError("Manifest paths must be canonical relative POSIX paths.")
    parts = value.split("/")
    if any(part in ("", ".", "..") for part in parts):
        raise ProtocolError("Manifest path contains an empty, dot, or traversal segment.")
    lowered = [part.casefold() for part in parts]
    if any(part in _FORBIDDEN_SEGMENTS for part in lowered):
        raise ProtocolError("Manifest path contains a protected credential directory.")
    name = lowered[-1]
    if name in _FORBIDDEN_NAMES or name.startswith(".env."):
        raise ProtocolError("Manifest path names a protected credential file.")
    if (name.startswith("firebase-adminsdk-") or
            name.endswith((".pem", ".key", ".p12", ".pfx", ".keystore", ".jks", ".mobileprovision"))):
        raise ProtocolError("Manifest path contains a private key or keystore.")
    return value


def workspace_manifest_digest(manifest: dict[str, Any]) -> str:
    """Hash canonical manifest contents excluding the self-referential digest field."""
    if not isinstance(manifest, dict):
        raise ProtocolError("Workspace manifest must be an object.")
    payload = {key: value for key, value in manifest.items() if key != "workspace_digest"}
    return hashlib.sha256(_canonical_json(payload)).hexdigest()


def validate_workspace_manifest(
    manifest: dict[str, Any],
    *,
    expected_attempt_id: str,
    expected_task_id: str,
    expected_approval_scope_digest: str,
    expected_fencing_token: str,
    allowed_paths: list[str],
    max_total_bytes: int = _MAX_TOTAL_BYTES,
) -> dict[str, Any]:
    """Validate a bounded file manifest before any staging or filesystem writes."""
    if (not isinstance(manifest, dict) or isinstance(manifest.get("schema_version"), bool) or manifest.get("schema_version") != 1 or
            set(manifest) != {
                "schema_version", "attempt_id", "task_id", "approval_scope_digest",
                "fencing_token", "files", "workspace_digest"
            }):
        raise ProtocolError("Unsupported or non-canonical workspace manifest schema.")
    if manifest.get("attempt_id") != _require_id(expected_attempt_id, "expected_attempt_id"):
        raise ProtocolError("Workspace manifest attempt identity mismatch.")
    if manifest.get("task_id") != _require_id(expected_task_id, "expected_task_id"):
        raise ProtocolError("Workspace manifest task identity mismatch.")
    if manifest.get("approval_scope_digest") != _require_digest(
        expected_approval_scope_digest, "expected_approval_scope_digest"
    ):
        raise ProtocolError("Expected approval scope digest is invalid.")
    if manifest.get("approval_scope_digest") != expected_approval_scope_digest:
        raise ProtocolError("Workspace manifest approval scope mismatch.")
    if not isinstance(expected_fencing_token, str) or not _TOKEN.fullmatch(expected_fencing_token):
        raise ProtocolError("Expected one-time fencing token is invalid.")
    if manifest.get("fencing_token") != expected_fencing_token:
        raise ProtocolError("Workspace manifest fencing token mismatch.")
    if not isinstance(allowed_paths, list) or not allowed_paths:
        raise ProtocolError("An explicit non-empty path allowlist is required.")
    prefixes = [_safe_relative_path(item).rstrip("/") for item in allowed_paths]
    files = manifest.get("files")
    if not isinstance(files, list) or not files or len(files) > _MAX_FILES:
        raise ProtocolError("Workspace manifest file count is outside the allowed range.")

    seen: set[str] = set()
    total = 0
    normalized_files = []
    for item in files:
        if not isinstance(item, dict) or set(item) != {"path", "size", "sha256", "mode"}:
            raise ProtocolError("Each file entry must contain exactly path, size, sha256, and mode.")
        path = _safe_relative_path(item["path"])
        key = path.casefold()
        if key in seen:
            raise ProtocolError("Workspace manifest contains duplicate or case-colliding paths.")
        seen.add(key)
        if not any(path == prefix or path.startswith(prefix + "/") for prefix in prefixes):
            raise ProtocolError("Workspace file is outside the approved path allowlist.")
        size = item["size"]
        if isinstance(size, bool) or not isinstance(size, int) or size < 0 or size > _MAX_FILE_BYTES:
            raise ProtocolError("Workspace file size is outside the per-file budget.")
        mode = item["mode"]
        if isinstance(mode, bool) or mode not in (0o644, 0o755):
            raise ProtocolError("Workspace file mode must be 0644 or 0755.")
        digest = _require_digest(item["sha256"], "file.sha256")
        total += size
        if total > max_total_bytes or total > _MAX_TOTAL_BYTES:
            raise ProtocolError("Workspace manifest exceeds the total staging budget.")
        normalized_files.append({"path": path, "size": size, "sha256": digest, "mode": mode})

    normalized = dict(manifest)
    normalized["files"] = normalized_files
    supplied_digest = _require_digest(manifest.get("workspace_digest"), "workspace_digest")
    calculated_digest = workspace_manifest_digest(normalized)
    if supplied_digest != calculated_digest:
        raise ProtocolError("Workspace manifest digest does not match its canonical contents.")
    return {
        "attempt_id": expected_attempt_id,
        "task_id": expected_task_id,
        "approval_scope_digest": expected_approval_scope_digest,
        "fencing_token": expected_fencing_token,
        "workspace_digest": calculated_digest,
        "file_count": len(normalized_files),
        "total_bytes": total,
        "files": normalized_files,
    }


def execution_receipt_payload(receipt: dict[str, Any]) -> bytes:
    """Return canonical signed bytes, excluding only the detached signature."""
    if not isinstance(receipt, dict):
        raise ProtocolError("Execution receipt must be an object.")
    return _canonical_json({key: value for key, value in receipt.items() if key != "signature"})


def validate_execution_receipt(
    receipt: dict[str, Any],
    *,
    expected_attempt_id: str,
    expected_task_id: str,
    expected_approval_scope_digest: str,
    expected_workspace_digest: str,
    expected_fencing_token: str,
    required_checks: list[str],
    expected_resource_limits: dict[str, int],
    signature_verifier: Callable[[bytes, str, str], bool] | None,
) -> dict[str, Any]:
    """Accept only a signed, identity-bound receipt with verified VM teardown.

    signature_verifier must perform real asymmetric signature verification against
    a pinned supervisor public key. No verifier means fail closed.
    """
    if (not isinstance(receipt, dict) or isinstance(receipt.get("schema_version"), bool) or receipt.get("schema_version") != 1 or
            set(receipt) != {
                "schema_version", "attempt_id", "task_id", "approval_scope_digest",
                "workspace_digest", "fencing_token", "sandbox_id", "exit_code",
                "started_at_ms", "finished_at_ms", "output_bytes", "output_digest",
                "network_policy", "secrets_exposed", "enforced_limits",
                "resource_enforcement", "checks", "teardown", "signing_key_id", "signature"
            }):
        raise ProtocolError("Unsupported or non-canonical execution receipt schema.")
    signature = receipt.get("signature")
    key_id = receipt.get("signing_key_id")
    if (not isinstance(signature, str) or not signature or len(signature) > 1024
            or not isinstance(key_id, str) or not key_id or len(key_id) > 128
            or signature_verifier is None):
        raise ProtocolError("A detached signature and trusted verifier are required.")
    if signature_verifier(execution_receipt_payload(receipt), signature, key_id) is not True:
        raise ProtocolError("Execution receipt signature verification failed.")

    expected = {
        "attempt_id": _require_id(expected_attempt_id, "expected_attempt_id"),
        "task_id": _require_id(expected_task_id, "expected_task_id"),
        "approval_scope_digest": _require_digest(expected_approval_scope_digest, "approval_scope_digest"),
        "workspace_digest": _require_digest(expected_workspace_digest, "workspace_digest"),
        "fencing_token": expected_fencing_token,
    }
    for field, value in expected.items():
        if receipt.get(field) != value:
            raise ProtocolError("Execution receipt " + field + " mismatch.")
    if not isinstance(expected_fencing_token, str) or not _TOKEN.fullmatch(expected_fencing_token):
        raise ProtocolError("Expected fencing token is invalid.")
    if not isinstance(receipt.get("sandbox_id"), str) or not receipt["sandbox_id"]:
        raise ProtocolError("Execution receipt sandbox identity is missing.")
    exit_code = receipt.get("exit_code")
    if isinstance(exit_code, bool) or not isinstance(exit_code, int) or not 0 <= exit_code <= 255:
        raise ProtocolError("Execution receipt exit code is invalid.")
    started = receipt.get("started_at_ms")
    finished = receipt.get("finished_at_ms")
    if (isinstance(started, bool) or not isinstance(started, int) or
            isinstance(finished, bool) or not isinstance(finished, int) or
            started < 0 or finished < started or finished - started > _MAX_WALL_CLOCK_MS):
        raise ProtocolError("Execution receipt wall-clock bounds are invalid.")
    output_bytes = receipt.get("output_bytes")
    if (isinstance(output_bytes, bool) or not isinstance(output_bytes, int) or
            not 0 <= output_bytes <= _MAX_OUTPUT_BYTES):
        raise ProtocolError("Execution receipt output budget is invalid.")
    if not isinstance(expected_resource_limits, dict) or set(expected_resource_limits) != {
        "cpu_millis", "memory_bytes", "disk_bytes", "pids", "wall_clock_ms", "output_bytes"
    }:
        raise ProtocolError("Exact approved resource limits are required.")
    resource_caps = {
        "cpu_millis": 16_000,
        "memory_bytes": 16 * 1024**3,
        "disk_bytes": 10 * 1024**3,
        "pids": 512,
        "wall_clock_ms": _MAX_WALL_CLOCK_MS,
        "output_bytes": _MAX_OUTPUT_BYTES,
    }
    for key, value in expected_resource_limits.items():
        if (isinstance(value, bool) or not isinstance(value, int)
                or value <= 0 or value > resource_caps[key]):
            raise ProtocolError("Approved resource limit " + key + " is outside the hard cap.")
    enforced = receipt.get("enforced_limits")
    if (not isinstance(enforced, dict) or
            set(enforced) != set(expected_resource_limits) or
            any(isinstance(value, bool) or not isinstance(value, int)
                for value in enforced.values()) or
            enforced != expected_resource_limits):
        raise ProtocolError("Execution receipt does not attest the exact approved resource limits.")
    enforcement = receipt.get("resource_enforcement")
    if not isinstance(enforcement, dict) or any(enforcement.get(key) is not True for key in (
        "cpu", "memory", "disk", "pids", "wall_clock", "output"
    )):
        raise ProtocolError("One or more OS-enforced resource limits are unconfirmed.")
    if output_bytes > expected_resource_limits["output_bytes"]:
        raise ProtocolError("Execution output exceeds its approved byte budget.")
    if finished - started > expected_resource_limits["wall_clock_ms"]:
        raise ProtocolError("Execution exceeded its approved wall-clock budget.")
    _require_digest(receipt.get("output_digest"), "output_digest")
    if receipt.get("network_policy") != "deny_all":
        raise ProtocolError("Execution receipt does not prove default-deny network policy.")
    if receipt.get("secrets_exposed") is not False:
        raise ProtocolError("Execution receipt reports or fails to rule out secret exposure.")
    checks = receipt.get("checks")
    if not isinstance(checks, dict) or any(checks.get(name) != "passed" for name in required_checks):
        raise ProtocolError("One or more required in-sandbox acceptance checks did not pass.")
    teardown = receipt.get("teardown")
    if not isinstance(teardown, dict) or any(teardown.get(field) is not True for field in (
        "confirmed", "vm_destroyed", "cgroup_empty", "process_tree_empty"
    )):
        raise ProtocolError("VM teardown is unconfirmed; attempt must be quarantined.")
    remaining_processes = teardown.get("remaining_processes")
    if (isinstance(remaining_processes, bool) or not isinstance(remaining_processes, int)
            or remaining_processes != 0):
        raise ProtocolError("Teardown receipt reports remaining processes.")
    if not isinstance(teardown.get("observer_id"), str) or not teardown["observer_id"]:
        raise ProtocolError("Independent teardown observer identity is required.")
    return {
        "verified": True,
        "attempt_id": expected_attempt_id,
        "task_id": expected_task_id,
        "workspace_digest": expected_workspace_digest,
        "output_digest": receipt["output_digest"],
        "exit_code": exit_code,
        "checks": dict(checks),
        "teardown_confirmed": True,
        "sandbox_id": receipt["sandbox_id"],
    }
