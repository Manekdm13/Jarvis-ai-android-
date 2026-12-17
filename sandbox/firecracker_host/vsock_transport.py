"""Mutually authenticated, bounded Firecracker guest transport over AF_VSOCK.

The caller supplies an SSLContext with certificate verification enabled and a
pinned peer certificate fingerprint. This transport authenticates the channel;
it does not attest guest kernel integrity or replace independent host observation.
"""
from __future__ import annotations

import hashlib
import json
import re
import socket
from pathlib import Path
import ssl
import struct
from typing import Any, Callable

from .guest_init import GuestInitError, decode_request

_MAX_FRAME = 64 * 1024
_HEADER = struct.Struct("!I")


class VsockTransportError(RuntimeError):
    """Guest channel setup, authentication, framing, or identity failed."""


def _fingerprint(cert_der: bytes) -> str:
    if not isinstance(cert_der, bytes) or not cert_der:
        raise VsockTransportError("TLS peer did not present a certificate.")
    return hashlib.sha256(cert_der).hexdigest()


def _recv_exact(sock: Any, count: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < count:
        part = sock.recv(count - len(chunks))
        if not part:
            raise VsockTransportError("Guest channel closed before the frame completed.")
        chunks.extend(part)
    return bytes(chunks)




def _perform_proxy_handshake(sock: Any, guest_port: int) -> None:
    """Complete Firecracker's newline-delimited CONNECT/OK proxy handshake."""
    sock.sendall(f"CONNECT {guest_port}\n".encode("ascii"))
    handshake = bytearray()
    while not handshake.endswith(b"\n") and len(handshake) <= 128:
        part = sock.recv(1)
        if not part:
            break
        handshake.extend(part)
    match = re.fullmatch(rb"OK ([0-9]+)\\n", bytes(handshake))
    if match is None:
        raise VsockTransportError("Firecracker returned an invalid vsock proxy handshake.")
    assigned_host_port = int(match.group(1))
    if not (1 << 30) <= assigned_host_port < (1 << 31):
        raise VsockTransportError("Firecracker returned an invalid host-side vsock port.")

def _send_frame(sock: Any, payload: bytes) -> None:
    if not isinstance(payload, bytes) or not 1 <= len(payload) <= _MAX_FRAME:
        raise VsockTransportError("Guest frame is empty or exceeds 64 KiB.")
    sock.sendall(_HEADER.pack(len(payload)) + payload)


def _recv_frame(sock: Any) -> bytes:
    size = _HEADER.unpack(_recv_exact(sock, _HEADER.size))[0]
    if not 1 <= size <= _MAX_FRAME:
        raise VsockTransportError("Guest frame length is outside the protocol budget.")
    return _recv_exact(sock, size)


class VsockGuestTransport:
    """One-shot mTLS client; one VM/attempt per connection."""

    def __init__(
        self,
        *,
        tls_context: ssl.SSLContext,
        expected_guest_cert_sha256: str,
        guest_server_name: str = "jarvis-firecracker-guest",
        socket_factory: Callable[..., Any] = socket.socket,
        timeout_seconds: float = 10.0,
    ):
        if not isinstance(tls_context, ssl.SSLContext):
            raise VsockTransportError("A configured TLS client context is required.")
        if tls_context.verify_mode != ssl.CERT_REQUIRED:
            raise VsockTransportError("Guest TLS certificate verification must be required.")
        pin = expected_guest_cert_sha256
        if not isinstance(pin, str) or len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
            raise VsockTransportError("A lowercase SHA-256 guest certificate pin is required.")
        if not 0.1 <= timeout_seconds <= 60:
            raise VsockTransportError("Guest transport timeout is outside hard bounds.")
        self.tls_context = tls_context
        if not isinstance(guest_server_name, str) or not guest_server_name or len(guest_server_name) > 253:
            raise VsockTransportError("Guest TLS server name is invalid.")
        self.expected_guest_cert_sha256 = pin
        self.guest_server_name = guest_server_name
        self.socket_factory = socket_factory
        self.timeout_seconds = timeout_seconds

    def run(
        self,
        *,
        vsock_uds_path: str,
        guest_port: int,
        request: dict[str, Any],
    ) -> dict[str, Any]:
        if (not isinstance(vsock_uds_path, str) or not vsock_uds_path.startswith("/")
                or len(vsock_uds_path) > 100 or "\\x00" in vsock_uds_path):
            raise VsockTransportError("Firecracker vsock UDS path must be absolute and bounded.")
        for value, low, high, label in (
            (guest_port, 1, 0xFFFFFFFF, "guest port"),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
                raise VsockTransportError(label + " is invalid.")
        if not isinstance(request, dict):
            raise VsockTransportError("Guest request must be an object.")
        try:
            raw_request = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
            decode_request(
                raw_request,
                expected_attempt_id=request.get("attempt_id"),
                expected_workspace_digest=request.get("workspace_digest"),
            )
        except (TypeError, ValueError, UnicodeError, GuestInitError) as exc:
            raise VsockTransportError("Host request failed guest protocol validation.") from exc

        raw_socket = None
        tls_socket = None
        try:
            # Firecracker exposes guest AF_VSOCK through a per-VM Unix socket.
            # Its host-side proxy handshake is CONNECT <port>\n / OK <port>\n.
            raw_socket = self.socket_factory(socket.AF_UNIX, socket.SOCK_STREAM)
            raw_socket.settimeout(self.timeout_seconds)
            raw_socket.connect(vsock_uds_path)
            _perform_proxy_handshake(raw_socket, guest_port)
            tls_socket = self.tls_context.wrap_socket(raw_socket, server_hostname=self.guest_server_name)
            raw_socket = None
            cert = tls_socket.getpeercert(binary_form=True)
            if _fingerprint(cert) != self.expected_guest_cert_sha256:
                raise VsockTransportError("Guest TLS certificate pin mismatch.")
            _send_frame(tls_socket, raw_request)
            raw_response = _recv_frame(tls_socket)
            response = json.loads(raw_response.decode("utf-8"))
            if not isinstance(response, dict):
                raise VsockTransportError("Guest response is not a JSON object.")
            # Reuse the canonical guest response validator at the host boundary.
            required = {"schema_version", "attempt_id", "exit_code", "output_bytes", "output_sha256", "output_b64"}
            if set(response) != required or response.get("attempt_id") != request["attempt_id"]:
                raise VsockTransportError("Guest response identity or schema mismatch.")
            return response
        except VsockTransportError:
            raise
        except (OSError, ssl.SSLError, ValueError, UnicodeError, struct.error) as exc:
            raise VsockTransportError("Authenticated AF_VSOCK guest exchange failed.") from exc
        finally:
            if tls_socket is not None:
                tls_socket.close()
            if raw_socket is not None:
                raw_socket.close()


class VsockGuestServer:
    """One-request guest endpoint; TLS client certificate is pinned to the host."""

    def __init__(
        self,
        *,
        tls_context: ssl.SSLContext,
        expected_host_cert_sha256: str,
        handler: Callable[[dict[str, Any]], tuple[int, bytes]],
        port: int = 4050,
        socket_factory: Callable[..., Any] = socket.socket,
    ):
        if not isinstance(tls_context, ssl.SSLContext) or tls_context.verify_mode != ssl.CERT_REQUIRED:
            raise VsockTransportError("Guest TLS server must require a trusted host client certificate.")
        pin = expected_host_cert_sha256
        if not isinstance(pin, str) or len(pin) != 64 or any(c not in "0123456789abcdef" for c in pin):
            raise VsockTransportError("A lowercase SHA-256 host certificate pin is required.")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 0xFFFFFFFF:
            raise VsockTransportError("Guest vsock port is invalid.")
        if not callable(handler):
            raise VsockTransportError("An allowlisted guest command handler is required.")
        self.tls_context = tls_context
        self.expected_host_cert_sha256 = pin
        self.handler = handler
        self.port = port
        self.socket_factory = socket_factory

    def serve_once(self) -> None:
        listener = self.socket_factory(socket.AF_VSOCK, socket.SOCK_STREAM)
        tls_peer = None
        try:
            listener.bind((socket.VMADDR_CID_ANY, self.port))
            listener.listen(1)
            raw_peer, _ = listener.accept()
            raw_peer.settimeout(10.0)
            tls_peer = self.tls_context.wrap_socket(raw_peer, server_side=True)
            peer_cert = tls_peer.getpeercert(binary_form=True)
            if _fingerprint(peer_cert) != self.expected_host_cert_sha256:
                raise VsockTransportError("Host TLS certificate pin mismatch.")
            raw_request = _recv_frame(tls_peer)
            value = json.loads(raw_request.decode("utf-8"))
            if not isinstance(value, dict):
                raise VsockTransportError("Guest request is not a JSON object.")
            request = decode_request(
                raw_request,
                expected_attempt_id=value.get("attempt_id"),
                expected_workspace_digest=value.get("workspace_digest"),
            )
            exit_code, output = self.handler(request)
            from .guest_init import encode_response
            response = encode_response(attempt_id=request["attempt_id"], exit_code=exit_code, output=output)
            _send_frame(tls_peer, response)
        except VsockTransportError:
            raise
        except (OSError, ssl.SSLError, ValueError, UnicodeError, GuestInitError) as exc:
            raise VsockTransportError("Guest AF_VSOCK request failed closed.") from exc
        finally:
            if tls_peer is not None:
                tls_peer.close()
            listener.close()


def make_guest_runner(
    transport: VsockGuestTransport,
    *,
    guest_port: int = 4050,
    timeout_seconds: int = 300,
) -> Callable[[Any, Any], dict[str, Any]]:
    """Adapt the mTLS transport to HostBackend's guest_runner callback."""
    if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 3600:
        raise VsockTransportError("Guest command timeout is outside hard bounds.")

    def run(request: Any, vm: Any) -> dict[str, Any]:
        attempt_id = getattr(request, "attempt_id", None)
        workspace_digest = getattr(request, "workspace_digest", None)
        command_profile = getattr(request, "command_profile", None)
        jail_root = getattr(vm, "jail_root", None)
        if not isinstance(jail_root, str) or not Path(jail_root).is_absolute():
            raise VsockTransportError("Launched VM has no trusted jail-root identity.")
        payload = {
            "schema_version": 1,
            "attempt_id": attempt_id,
            "workspace_digest": workspace_digest,
            "command_profile": command_profile,
            "timeout_seconds": timeout_seconds,
        }
        return transport.run(
            vsock_uds_path=str(Path(jail_root) / "vsock.sock"),
            guest_port=guest_port,
            request=payload,
        )

    return run
