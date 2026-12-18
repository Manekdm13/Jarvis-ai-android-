"""Separately credentialed Unix-socket teardown attestation service.

Run under a dedicated systemd identity, never inside the Firecracker launcher.
The default observer identity is intentionally unqualified: a valid signature
proves which service answered, not that the host has passed security review.
"""
from __future__ import annotations

import argparse
import base64
import grp
import json
import os
import socket
import stat
import struct
import subprocess
from pathlib import Path
from typing import Any, Callable

from .independent_observer import IndependentTeardownObserver, ObservationError

_MAX_FRAME = 8192
_HEADER = struct.Struct("!I")


class ObserverServiceError(RuntimeError):
    pass


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _read_exact(conn: socket.socket, size: int) -> bytes:
    result = bytearray()
    while len(result) < size:
        part = conn.recv(size - len(result))
        if not part:
            raise ObserverServiceError("Observer IPC frame ended early.")
        result.extend(part)
    return bytes(result)


def _read_frame(conn: socket.socket) -> dict[str, Any]:
    size = _HEADER.unpack(_read_exact(conn, _HEADER.size))[0]
    if not 1 <= size <= _MAX_FRAME:
        raise ObserverServiceError("Observer IPC frame exceeds its byte budget.")
    value = json.loads(_read_exact(conn, size).decode("utf-8"))
    if not isinstance(value, dict):
        raise ObserverServiceError("Observer IPC request must be a JSON object.")
    return value


def _write_frame(conn: socket.socket, value: dict[str, Any]) -> None:
    payload = _canonical(value)
    if not 1 <= len(payload) <= _MAX_FRAME:
        raise ObserverServiceError("Observer IPC response exceeds its byte budget.")
    conn.sendall(_HEADER.pack(len(payload)) + payload)


class OpenSSLDetachedSigner:
    """Ed25519 detached signer backed by a key readable only by observer UID."""

    def __init__(self, private_key_path: str, *, openssl_path: str = "/usr/bin/openssl"):
        key = Path(private_key_path)
        if not key.is_absolute() or key.is_symlink() or not key.is_file():
            raise ObserverServiceError("Observer signing key must be an existing absolute regular file.")
        info = key.stat(follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                or stat.S_IMODE(info.st_mode) != 0o400):
            raise ObserverServiceError("Observer signing key must be owned by observer UID and mode 0400.")
        binary = Path(openssl_path)
        if not binary.is_absolute() or not binary.is_file() or binary.is_symlink():
            raise ObserverServiceError("Pinned OpenSSL executable is unavailable.")
        self.key_path = str(key)
        self.openssl_path = str(binary)

    def sign(self, payload: bytes) -> str:
        result = subprocess.run(
            [self.openssl_path, "pkeyutl", "-sign", "-rawin", "-inkey", self.key_path],
            input=payload, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            timeout=5, check=False,
            env={"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C"},
        )
        if result.returncode != 0 or not result.stdout or len(result.stdout) > 1024:
            raise ObserverServiceError("Observer signing operation failed.")
        return base64.b64encode(result.stdout).decode("ascii")


class ObserverUnixService:
    def __init__(
        self,
        *,
        socket_path: str,
        observer: IndependentTeardownObserver,
        signer: Callable[[bytes], str],
        allowed_peer_uid: int,
        socket_gid: int,
        observer_id: str = "host-observer-unqualified",
        signing_key_id: str = "observer-ed25519-v1",
    ):
        if not os.path.isabs(socket_path) or len(socket_path) > 100:
            raise ObserverServiceError("Observer socket path must be absolute and bounded.")
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (allowed_peer_uid, socket_gid)):
            raise ObserverServiceError("Observer peer credentials are invalid.")
        if (not observer_id or len(observer_id) > 128 or not signing_key_id
                or len(signing_key_id) > 128 or not callable(signer)):
            raise ObserverServiceError("Observer identity, signing key ID, or signer is invalid.")
        self.socket_path = socket_path
        self.observer = observer
        self.signer = signer
        self.allowed_peer_uid = allowed_peer_uid
        self.socket_gid = socket_gid
        self.observer_id = observer_id
        self.signing_key_id = signing_key_id

    def _handle(self, conn: socket.socket) -> None:
        if not hasattr(socket, "SO_PEERCRED"):
            raise ObserverServiceError("Kernel peer credential checks are unavailable.")
        credentials = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", credentials)
        if uid != self.allowed_peer_uid:
            raise ObserverServiceError("Observer IPC peer UID is not authorized.")
        request = _read_frame(conn)
        required = {"schema_version", "attempt_id", "netns_name", "tap_name", "cgroup_path", "jail_root", "nonce"}
        if (set(request) != required or isinstance(request.get("schema_version"), bool)
                or request.get("schema_version") != 1):
            raise ObserverServiceError("Observer request schema is invalid.")
        nonce = request["nonce"]
        if not isinstance(nonce, str) or len(nonce) != 64 or any(c not in "0123456789abcdef" for c in nonce):
            raise ObserverServiceError("Observer request nonce is invalid.")
        evidence = self.observer.observe(
            attempt_id=request["attempt_id"],
            netns_name=request["netns_name"],
            tap_name=request["tap_name"],
            cgroup_path=request["cgroup_path"],
            jail_root=request["jail_root"],
        )
        unsigned = {
            "schema_version": 1,
            "observer_id": self.observer_id,
            "nonce": nonce,
            "attempt_id": request["attempt_id"],
            "evidence": {
                "vm_process_absent": evidence.vm_process_absent,
                "cgroup_empty": evidence.cgroup_empty,
                "process_tree_empty": evidence.process_tree_empty,
                "network_namespace_removed": evidence.network_namespace_removed,
                "tap_device_removed": evidence.tap_device_removed,
                "writable_mounts_absent": evidence.writable_mounts_absent,
                "observed_attempt_id": evidence.observed_attempt_id,
            },
        }
        signature = self.signer(_canonical(unsigned))
        _write_frame(conn, {**unsigned, "signing_key_id": self.signing_key_id, "signature": signature})

    def serve_forever(self) -> None:
        path = Path(self.socket_path)
        if path.exists() or path.is_symlink():
            raise ObserverServiceError("Refusing to replace an existing observer socket path.")
        if not path.parent.is_dir() or path.parent.is_symlink():
            raise ObserverServiceError("Observer socket directory must be pre-provisioned.")
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(self.socket_path)
            os.chmod(self.socket_path, 0o660)
            os.chown(self.socket_path, -1, self.socket_gid)
            server.listen(16)
            while True:
                conn, _ = server.accept()
                with conn:
                    try:
                        self._handle(conn)
                    except (ObserverServiceError, ObservationError, OSError, ValueError, KeyError, TypeError):
                        # Fail closed; no unsigned or partial evidence is returned.
                        continue
        finally:
            server.close()
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass


def _qualified_observer_id(value: str) -> str:
    if (not isinstance(value, str) or not value.strip() or len(value) > 128
            or value == "host-observer-unqualified"):
        raise ObserverServiceError("A provisioned, qualified observer identity is required.")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default="/run/jarvis-observer/observer.sock")
    parser.add_argument("--key", required=True)
    parser.add_argument("--peer-uid", type=int, required=True)
    parser.add_argument("--key-id", default="observer-ed25519-v1")
    parser.add_argument("--observer-id", required=True)
    parser.add_argument("--cgroup-parent", default="/sys/fs/cgroup/jarvis.slice")
    parser.add_argument("--netns-root", default="/run/netns")
    args = parser.parse_args()
    observer_id = _qualified_observer_id(args.observer_id)
    signer = OpenSSLDetachedSigner(args.key)
    observer = IndependentTeardownObserver(
        cgroup_parent=args.cgroup_parent,
        netns_root=args.netns_root,
        run=subprocess.run,
    )
    service = ObserverUnixService(
        socket_path=args.socket,
        observer=observer,
        signer=signer.sign,
        allowed_peer_uid=args.peer_uid,
        socket_gid=grp.getgrnam("jarvis-host").gr_gid,
        observer_id=observer_id,
        signing_key_id=args.key_id,
    )
    service.serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
