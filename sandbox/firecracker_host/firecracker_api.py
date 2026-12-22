"""Minimal Firecracker HTTP API client over a private Unix-domain socket."""
from __future__ import annotations

import http.client
import json
import re
import socket
from typing import Any


class FirecrackerAPIError(RuntimeError):
    """Firecracker rejected a configuration or lifecycle request."""


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, socket_path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.socket_path = socket_path

    def connect(self) -> None:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect(self.socket_path)
        except Exception:
            sock.close()
            raise
        self.sock = sock


class FirecrackerAPI:
    """Strict, bounded API calls; callers must supply only trusted host config."""

    def __init__(self, socket_path: str, *, timeout_seconds: float = 5.0):
        if not socket_path.startswith("/") or len(socket_path) > 100:
            raise ValueError("Firecracker API socket path must be absolute and bounded.")
        if not 0.1 <= timeout_seconds <= 30:
            raise ValueError("Firecracker API timeout is outside the allowed range.")
        self.socket_path = socket_path
        self.timeout_seconds = timeout_seconds

    def request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        if method not in ("PUT", "PATCH", "GET") or not path.startswith("/") or ".." in path:
            raise FirecrackerAPIError("Unsupported Firecracker API operation.")
        raw = None if body is None else json.dumps(body, separators=(",", ":"), allow_nan=False)
        connection = _UnixHTTPConnection(self.socket_path, self.timeout_seconds)
        try:
            connection.request(method, path, body=raw, headers={"Content-Type": "application/json"})
            response = connection.getresponse()
            payload = response.read(64 * 1024 + 1)
            if len(payload) > 64 * 1024:
                raise FirecrackerAPIError("Firecracker API response exceeded its byte budget.")
            if response.status not in (200, 204):
                raise FirecrackerAPIError(f"Firecracker API rejected request ({response.status}).")
            if not payload:
                return {}
            decoded = json.loads(payload.decode("utf-8"))
            if not isinstance(decoded, dict):
                raise FirecrackerAPIError("Firecracker API returned a non-object response.")
            return decoded
        except (OSError, TimeoutError, UnicodeError, json.JSONDecodeError) as exc:
            raise FirecrackerAPIError("Firecracker API transport or response validation failed.") from exc
        finally:
            connection.close()

    def configure_and_start(self, *, vcpu_count: int, memory_mib: int,
                            kernel_path: str = "/kernel", initrd_path: str = "/initrd",
                            rootfs_path: str = "/rootfs",
                            boot_args: str, tap_name: str,
                            vsock_path: str = "/vsock.sock", guest_cid: int = 3,
                            attempt_id: str | None = None,
                            workspace_digest: str | None = None,
                            workspace_drive_path: str = "/workspace-drive",
                            output_drive_path: str = "/output-drive",
                            credentials_drive_path: str = "/credentials-drive") -> None:
        if not 1 <= vcpu_count <= 16 or not 128 <= memory_mib <= 16384:
            raise FirecrackerAPIError("VM dimensions exceed hard limits.")
        for path in (kernel_path, initrd_path, rootfs_path):
            if not path.startswith("/") or ".." in path.split("/"):
                raise FirecrackerAPIError("Guest image paths must be absolute jail paths.")
        if not tap_name or len(tap_name) > 15 or "/" in tap_name:
            raise FirecrackerAPIError("TAP interface identity is invalid.")
        if not boot_args or len(boot_args) > 2048 or "\x00" in boot_args:
            raise FirecrackerAPIError("Guest boot arguments are invalid.")
        if (attempt_id is None) != (workspace_digest is None):
            raise FirecrackerAPIError("Attempt identity and workspace digest must be supplied together.")
        if attempt_id is not None:
            if not isinstance(attempt_id, str) or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,47}", attempt_id):
                raise FirecrackerAPIError("Guest attempt identity is invalid.")
            if not isinstance(workspace_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", workspace_digest):
                raise FirecrackerAPIError("Guest workspace digest is invalid.")
            tokens = boot_args.split()
            if any(token.startswith(("jarvis.attempt_id=", "jarvis.workspace_digest=")) for token in tokens):
                raise FirecrackerAPIError("Guest identity must not be pre-injected into boot arguments.")
            boot_args = boot_args + f" jarvis.attempt_id={attempt_id} jarvis.workspace_digest={workspace_digest}"
            if len(boot_args) > 2048:
                raise FirecrackerAPIError("Bound guest boot arguments exceed the kernel command-line budget.")
        if not vsock_path.startswith("/") or ".." in vsock_path.split("/") or len(vsock_path) > 100:
            raise FirecrackerAPIError("Guest vsock UDS path is invalid.")
        if isinstance(guest_cid, bool) or not isinstance(guest_cid, int) or not 3 <= guest_cid <= 0xFFFFFFFF:
            raise FirecrackerAPIError("Guest vsock CID is invalid.")

        drive_paths = (workspace_drive_path, output_drive_path, credentials_drive_path)
        for drive_path in drive_paths:
            if not drive_path.startswith("/") or ".." in drive_path.split("/") or len(drive_path) > 100:
                raise FirecrackerAPIError("Guest data drive paths must be absolute bounded jail paths.")
        if len(set(drive_paths)) != len(drive_paths) or any(
            drive_path in (kernel_path, initrd_path, rootfs_path) for drive_path in drive_paths
        ):
            raise FirecrackerAPIError("Guest drive paths must be distinct.")

        self.request("PUT", "/machine-config", {
            "vcpu_count": vcpu_count,
            "mem_size_mib": memory_mib,
            "smt": False,
            "track_dirty_pages": False,
        })
        self.request("PUT", "/boot-source", {
            "kernel_image_path": kernel_path,
            "initrd_path": initrd_path,
            "boot_args": boot_args,
        })
        self.request("PUT", "/drives/rootfs", {
            "drive_id": "rootfs",
            "path_on_host": rootfs_path,
            "is_root_device": True,
            "is_read_only": True,
        })
        self.request("PUT", "/drives/workspace", {
            "drive_id": "workspace",
            "path_on_host": workspace_drive_path,
            "is_root_device": False,
            "is_read_only": True,
        })
        self.request("PUT", "/drives/output", {
            "drive_id": "output",
            "path_on_host": output_drive_path,
            "is_root_device": False,
            "is_read_only": False,
        })
        self.request("PUT", "/drives/credentials", {
            "drive_id": "credentials",
            "path_on_host": credentials_drive_path,
            "is_root_device": False,
            "is_read_only": True,
        })
        self.request("PUT", "/network-interfaces/eth0", {
            "iface_id": "eth0",
            "host_dev_name": tap_name,
            "guest_mac": "06:00:AC:10:00:02",
        })
        self.request("PUT", "/vsock", {
            "guest_cid": guest_cid,
            "uds_path": vsock_path,
        })
        self.request("PUT", "/actions", {"action_type": "InstanceStart"})
