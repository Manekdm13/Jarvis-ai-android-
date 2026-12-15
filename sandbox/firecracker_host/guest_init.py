"""Guest-init contract helpers for a minimal Firecracker Linux image.

The actual init entrypoint is shipped into the immutable guest rootfs by the
image build. This module defines bounded framing and never executes a host path.
"""
from __future__ import annotations

import base64
import hashlib
import json
import re
from typing import Any


class GuestInitError(RuntimeError):
    pass


_MAX_REQUEST = 64 * 1024
_MAX_RESPONSE = 64 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_DIGEST = re.compile(r"^[0-9a-f]{64}$")


def _valid_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def decode_request(raw: bytes, *, expected_attempt_id: str,
                   expected_workspace_digest: str) -> dict[str, Any]:
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= _MAX_REQUEST:
        raise GuestInitError("Guest request is empty or exceeds the protocol budget.")
    if not _valid_id(expected_attempt_id) or not isinstance(expected_workspace_digest, str) or not _DIGEST.fullmatch(expected_workspace_digest):
        raise GuestInitError("Expected guest request identity is invalid.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GuestInitError("Guest request is not valid UTF-8 JSON.") from exc
    if not isinstance(value, dict) or set(value) != {
        "schema_version", "attempt_id", "workspace_digest", "command_profile", "timeout_seconds"
    }:
        raise GuestInitError("Guest request schema is not canonical.")
    schema_version = value["schema_version"]
    if isinstance(schema_version, bool) or not isinstance(schema_version, int) or schema_version != 1:
        raise GuestInitError("Guest request schema version is invalid.")
    attempt_id = value["attempt_id"]
    if not _valid_id(attempt_id) or attempt_id != expected_attempt_id:
        raise GuestInitError("Guest request identity mismatch.")
    digest = value["workspace_digest"]
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest) or digest != expected_workspace_digest:
        raise GuestInitError("Guest workspace digest mismatch.")
    profile = value["command_profile"]
    if not _valid_id(profile):
        raise GuestInitError("Guest command profile is invalid.")
    timeout = value["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
        raise GuestInitError("Guest timeout is outside the hard limit.")
    return value


def encode_response(*, attempt_id: str, exit_code: int, output: bytes) -> bytes:
    if not _valid_id(attempt_id) or isinstance(exit_code, bool) or not isinstance(exit_code, int) or not 0 <= exit_code <= 255:
        raise GuestInitError("Guest response identity or exit status is invalid.")
    if not isinstance(output, bytes) or len(output) > _MAX_RESPONSE:
        raise GuestInitError("Guest response exceeds the output budget.")
    payload = {
        "schema_version": 1, "attempt_id": attempt_id, "exit_code": exit_code,
        "output_bytes": len(output), "output_sha256": hashlib.sha256(output).hexdigest(),
        "output_b64": base64.b64encode(output).decode("ascii"),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
