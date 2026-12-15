"""Guest-init contract helpers for a minimal Firecracker Linux image.

The actual init entrypoint is shipped into the immutable guest rootfs by the
image build. This module defines bounded framing and never executes a host path.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
import struct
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
    if isinstance(value["schema_version"], bool) or value["schema_version"] != 1 or value["attempt_id"] != expected_attempt_id:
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


def _recv_exact(conn: Any, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = conn.recv(size - len(chunks))
        if not part:
            raise GuestInitError("Host closed the guest channel mid-frame.")
        chunks.extend(part)
    return bytes(chunks)


def serve_vsock_connection(
    conn: Any,
    *,
    expected_attempt_id: str,
    expected_workspace_digest: str,
    executor: Any,
) -> None:
    """Serve one already-accepted vsock stream using an explicit allowlist executor.

    The immutable guest init must provide the executor that maps command_profile
    to a fixed, audited command set. This helper never accepts a host path,
    shell string, argv, or executable name from the request.
    """
    if not callable(executor):
        raise GuestInitError("An explicit guest command-profile executor is required.")
    try:
        conn.settimeout(5)
        request_size = struct.unpack("!I", _recv_exact(conn, 4))[0]
        if not 1 <= request_size <= _MAX_REQUEST:
            raise GuestInitError("Guest request frame exceeds its byte budget.")
        request = decode_request(
            _recv_exact(conn, request_size),
            expected_attempt_id=expected_attempt_id,
            expected_workspace_digest=expected_workspace_digest,
        )
        conn.settimeout(request["timeout_seconds"])
        exit_code, output = executor(
            request["command_profile"],
            request["timeout_seconds"],
        )
        response = encode_response(
            attempt_id=expected_attempt_id,
            exit_code=exit_code,
            output=output,
        )
        conn.sendall(struct.pack("!I", len(response)) + response)
    except (OSError, TimeoutError) as exc:
        raise GuestInitError("Guest vsock channel failed or timed out.") from exc


def create_vsock_listener(*, port: int = 52, backlog: int = 1) -> Any:
    """Create the guest-only AF_VSOCK listener; never binds a network interface."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise GuestInitError("Guest vsock port is invalid.")
    if isinstance(backlog, bool) or not isinstance(backlog, int) or not 1 <= backlog <= 8:
        raise GuestInitError("Guest vsock backlog is invalid.")
    if not hasattr(socket, "AF_VSOCK") or not hasattr(socket, "VMADDR_CID_ANY"):
        raise GuestInitError("This guest kernel/Python build does not support AF_VSOCK.")
    listener = socket.socket(socket.AF_VSOCK, socket.SOCK_STREAM)
    try:
        listener.bind((socket.VMADDR_CID_ANY, port))
        listener.listen(backlog)
        return listener
    except Exception:
        listener.close()
        raise
