"""Guest-init contract helpers for a minimal Firecracker Linux image.

The actual init entrypoint is shipped into the immutable guest rootfs by the
image build. This module defines bounded framing and never executes a host path.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any


class GuestInitError(RuntimeError):
    pass


_MAX_REQUEST = 64 * 1024
_MAX_RESPONSE = 64 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def decode_request(raw: bytes, *, expected_attempt_id: str,
                   expected_workspace_digest: str) -> dict[str, Any]:
    if not isinstance(raw, bytes) or not 1 <= len(raw) <= _MAX_REQUEST:
        raise GuestInitError("Guest request is empty or exceeds the protocol budget.")
    try:
        value = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise GuestInitError("Guest request is not valid UTF-8 JSON.") from exc
    if not isinstance(value, dict) or set(value) != {
        "schema_version", "attempt_id", "workspace_digest", "command_profile", "timeout_seconds"
    }:
        raise GuestInitError("Guest request schema is not canonical.")
    if value["schema_version"] != 1 or value["attempt_id"] != expected_attempt_id:
        raise GuestInitError("Guest request identity mismatch.")
    if not _ID.fullmatch(value["attempt_id"]):
        raise GuestInitError("Guest attempt identity is invalid.")
    digest = value["workspace_digest"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest) or digest != expected_workspace_digest:
        raise GuestInitError("Guest workspace digest mismatch.")
    profile = value["command_profile"]
    if not isinstance(profile, str) or not _ID.fullmatch(profile):
        raise GuestInitError("Guest command profile is invalid.")
    timeout = value["timeout_seconds"]
    if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 3600:
        raise GuestInitError("Guest timeout is outside the hard limit.")
    return value


def encode_response(*, attempt_id: str, exit_code: int, output: bytes) -> bytes:
    if not _ID.fullmatch(attempt_id) or isinstance(exit_code, bool) or not isinstance(exit_code, int) or not 0 <= exit_code <= 255:
        raise GuestInitError("Guest response identity or exit status is invalid.")
    if not isinstance(output, bytes) or len(output) > _MAX_RESPONSE:
        raise GuestInitError("Guest response exceeds the output budget.")
    payload = {
        "schema_version": 1, "attempt_id": attempt_id, "exit_code": exit_code,
        "output_bytes": len(output), "output_sha256": hashlib.sha256(output).hexdigest(),
        "output_b64": __import__("base64").b64encode(output).decode("ascii"),
    }
    return json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
