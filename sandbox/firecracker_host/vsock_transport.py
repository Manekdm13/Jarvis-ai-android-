"""Bounded host-side guest RPC over Firecracker's vsock UDS proxy.

This transport never uses the VM network interface. Firecracker exposes a
host Unix socket; the host connects to it, performs the documented CONNECT
handshake, then exchanges length-prefixed canonical JSON messages.
"""
from __future__ import annotations

import json
import re
import socket
import struct
from pathlib import Path
from typing import Any, Callable

from .supervisor import AttemptRequest


class VsockTransportError(RuntimeError):
    """The guest vsock channel could not complete a bounded RPC."""


_PORT = 1052
_MAX_REQUEST = 64 * 1024
_MAX_RESPONSE = 64 * 1024
_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")


def encode_frame(payload: bytes, *, maximum: int) -> bytes:
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= maximum:
        raise VsockTransportError("Guest frame is empty or exceeds its byte budget.")
    return struct.pack("!I", len(payload)) + payload


def _recv_exact(sock: Any, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = sock.recv(size - len(chunks))
        if not part:
            raise VsockTransportError("Guest closed the vsock stream mid-frame.")
        chunks.extend(part)
    return bytes(chunks)


def recv_frame(sock: Any, *, maximum: int) -> bytes:
    length = struct.unpack("!I", _recv_exact(sock, 4))[0]
    if not 1 <= length <= maximum:
        raise VsockTransportError("Guest frame length exceeds the protocol budget.")
    return _recv_exact(sock, length)


class VsockGuestTransport:
    """Callable guest_runner for FirecrackerHostBackend.

    The socket path is derived from the exact jail root returned by the
    launcher. There is no TCP, TAP, DNS, or fallback transport.
    """

    def __init__(
        self,
        *,
        port: int = _PORT,
        timeout_seconds: int = 300,
        socket_factory: Callable[..., Any] = socket.socket,
    ):
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("vsock port is invalid.")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 3600:
            raise ValueError("guest RPC timeout is outside the hard limit.")
        self.port = port
        self.timeout_seconds = timeout_seconds
        self.socket_factory = socket_factory

    def __call__(self, request: AttemptRequest, vm: Any) -> dict[str, Any]:
        if not _ID.fullmatch(request.attempt_id):
            raise VsockTransportError("Attempt identity is invalid.")
        if not re.fullmatch(r"[0-9a-f]{64}", request.workspace_digest):
            raise VsockTransportError("Workspace digest is invalid.")
        if not _ID.fullmatch(request.command_profile):
            raise VsockTransportError("Command profile is invalid.")
        jail_root = Path(vm.jail_root)
        socket_path = jail_root / "vsock.sock"
        if not socket_path.is_absolute() or len(str(socket_path)) > 100:
            raise VsockTransportError("Firecracker vsock socket path is invalid.")
        payload = json.dumps({
            "schema_version": 1,
            "attempt_id": request.attempt_id,
            "workspace_digest": request.workspace_digest,
            "command_profile": request.command_profile,
            "timeout_seconds": self.timeout_seconds,
        }, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
        frame = encode_frame(payload, maximum=_MAX_REQUEST)

        sock = self.socket_factory(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(min(30, self.timeout_seconds))
            sock.connect(str(socket_path))
            sock.sendall(f"CONNECT {self.port}\n".encode("ascii"))
            handshake = bytearray()
            while len(handshake) <= 64 and not handshake.endswith(b"\n"):
                part = sock.recv(1)
                if not part:
                    raise VsockTransportError("Firecracker vsock proxy closed during handshake.")
                handshake.extend(part)
            # Firecracker acknowledges with an ephemeral HOST-SIDE port, not
            # the guest destination port. Host-initiated connections reserve
            # [2^30, 2^31) for that assigned port (Firecracker vsock.md).
            match = re.fullmatch(rb"OK ([0-9]+)\n", bytes(handshake))
            if match is None:
                raise VsockTransportError("Firecracker vsock proxy returned an invalid handshake.")
            assigned_host_port = int(match.group(1))
            if not (1 << 30) <= assigned_host_port < (1 << 31):
                raise VsockTransportError("Firecracker vsock proxy returned an invalid host-side port.")
            sock.settimeout(self.timeout_seconds)
            sock.sendall(frame)
            raw = recv_frame(sock, maximum=_MAX_RESPONSE)
            try:
                result = json.loads(raw.decode("utf-8"))
            except (UnicodeError, json.JSONDecodeError) as exc:
                raise VsockTransportError("Guest response is not valid UTF-8 JSON.") from exc
            if not isinstance(result, dict):
                raise VsockTransportError("Guest response must be a JSON object.")
            return result
        except VsockTransportError:
            raise
        except (OSError, TimeoutError) as exc:
            raise VsockTransportError("Guest vsock connection failed or timed out.") from exc
        finally:
            sock.close()
