"""Authenticated IPC and Ed25519 attestations for the independent host observer.

The observer runs as a distinct OS identity. The launcher receives only the
observer's public key; the signing key never enters the supervisor or guest.
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import re
import secrets
import socket
import stat
import struct
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from .independent_observer import IndependentTeardownObserver
from .supervisor import TeardownEvidence

_MAX_FRAME = 16 * 1024
_NONCE = re.compile(r"^[a-f0-9]{64}$")
_OBSERVER_ID = re.compile(r"^[a-z0-9][a-z0-9._-]{2,63}$")
_ATTEMPT_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
_REQUEST_FIELDS = {
    "schema_version", "nonce", "attempt_id", "netns_name",
    "tap_name", "cgroup_path", "jail_root", "netns_inode",
}
_EVIDENCE_FIELDS = {
    "vm_process_absent", "cgroup_empty", "process_tree_empty",
    "network_namespace_removed", "tap_device_removed", "writable_mounts_absent",
    "observer_id", "observed_attempt_id",
}


class ObserverServiceError(RuntimeError):
    """An observer IPC request or attestation is invalid."""


def _canonical(value: dict[str, Any]) -> bytes:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"),
                          ensure_ascii=False, allow_nan=False).encode("utf-8")
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ObserverServiceError("Observer message is not canonical JSON.") from exc


def _strict_json(raw: bytes) -> dict[str, Any]:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ObserverServiceError("Duplicate JSON field in observer message.")
            result[key] = value
        return result
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (UnicodeError, ValueError) as exc:
        raise ObserverServiceError("Observer message is not valid JSON.") from exc
    if not isinstance(value, dict):
        raise ObserverServiceError("Observer message must be an object.")
    return value


def _read_exact(stream: socket.socket, size: int) -> bytes:
    chunks = bytearray()
    while len(chunks) < size:
        part = stream.recv(size - len(chunks))
        if not part:
            raise ObserverServiceError("Observer IPC connection closed mid-frame.")
        chunks.extend(part)
    return bytes(chunks)


def _read_frame(stream: socket.socket) -> bytes:
    size = struct.unpack("!I", _read_exact(stream, 4))[0]
    if size < 2 or size > _MAX_FRAME:
        raise ObserverServiceError("Observer IPC frame exceeds its size limit.")
    return _read_exact(stream, size)


def _write_frame(stream: socket.socket, value: dict[str, Any]) -> None:
    payload = _canonical(value)
    if len(payload) > _MAX_FRAME:
        raise ObserverServiceError("Observer IPC response exceeds its size limit.")
    stream.sendall(struct.pack("!I", len(payload)) + payload)


def _peer_credentials(stream: socket.socket) -> tuple[int, int, int]:
    if not hasattr(socket, "SO_PEERCRED"):
        raise ObserverServiceError("Linux peer credential checks are unavailable.")
    raw = stream.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)


def _validate_key_file(path: str, *, private: bool) -> Path:
    key = Path(path)
    if not key.is_absolute() or key.is_symlink():
        raise ObserverServiceError("Observer key path must be absolute and must not be a symlink.")
    try:
        info = key.lstat()
    except OSError as exc:
        raise ObserverServiceError("Observer key file is unavailable.") from exc
    if not stat.S_ISREG(info.st_mode):
        raise ObserverServiceError("Observer key must be a regular file.")
    if private and (info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) & 0o077):
        raise ObserverServiceError("Observer private key must be owned by the observer and mode 0600 or stricter.")
    if not private and stat.S_IMODE(info.st_mode) & 0o022:
        raise ObserverServiceError("Pinned observer public key must not be group- or world-writable.")
    return key


class OpenSSLEd25519:
    """Small fixed-argv Ed25519 wrapper; no shell and no guest-controlled arguments."""

    def __init__(self, *, private_key: str | None = None,
                 public_key: str | None = None, openssl_bin: str = "/usr/bin/openssl"):
        binary = Path(openssl_bin)
        if not binary.is_absolute() or not binary.is_file() or not os.access(binary, os.X_OK):
            raise ObserverServiceError("A fixed absolute OpenSSL executable is required.")
        self.openssl_bin = str(binary)
        self.private_key = _validate_key_file(private_key, private=True) if private_key else None
        self.public_key = _validate_key_file(public_key, private=False) if public_key else None
        if self.private_key is None and self.public_key is None:
            raise ObserverServiceError("At least one observer signing or verification key is required.")

    @staticmethod
    def _payload_file(directory: str, payload: bytes) -> str:
        path = Path(directory) / "payload.bin"
        path.write_bytes(payload)
        os.chmod(path, 0o600)
        return str(path)

    def sign(self, payload: bytes) -> bytes:
        if self.private_key is None:
            raise ObserverServiceError("Observer signing key is not configured.")
        with tempfile.TemporaryDirectory(prefix="jarvis-observer-sign-") as directory:
            os.chmod(directory, 0o700)
            source = self._payload_file(directory, payload)
            try:
                result = subprocess.run(
                    [self.openssl_bin, "pkeyutl", "-sign", "-inkey", str(self.private_key),
                     "-rawin", "-in", source],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=5, check=False, env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                )
            except (OSError, subprocess.TimeoutExpired) as exc:
                raise ObserverServiceError("Observer signing operation failed.") from exc
            if result.returncode != 0 or len(result.stdout) != 64:
                raise ObserverServiceError("Observer signing operation returned an invalid Ed25519 signature.")
            return result.stdout

    def verify(self, payload: bytes, signature: bytes) -> bool:
        if self.public_key is None or len(signature) != 64:
            return False
        with tempfile.TemporaryDirectory(prefix="jarvis-observer-verify-") as directory:
            os.chmod(directory, 0o700)
            source = self._payload_file(directory, payload)
            signature_path = Path(directory) / "signature.bin"
            signature_path.write_bytes(signature)
            os.chmod(signature_path, 0o600)
            try:
                result = subprocess.run(
                    [self.openssl_bin, "pkeyutl", "-verify", "-pubin", "-inkey",
                     str(self.public_key), "-rawin", "-in", source, "-sigfile", str(signature_path)],
                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    timeout=5, check=False, env={"PATH": "/usr/bin:/bin", "LANG": "C"},
                )
            except (OSError, subprocess.TimeoutExpired):
                return False
            return result.returncode == 0


class ObserverAttestationService:
    """Request handler hosted by the separately credentialed observer process."""

    def __init__(self, observer: IndependentTeardownObserver, signer: OpenSSLEd25519,
                 *, observer_id: str, expected_peer_uid: int = 0,
                 clock_ms: Callable[[], int] | None = None):
        if not _OBSERVER_ID.fullmatch(observer_id):
            raise ObserverServiceError("Observer identity is invalid.")
        if isinstance(expected_peer_uid, bool) or not isinstance(expected_peer_uid, int) or expected_peer_uid < 0:
            raise ObserverServiceError("Expected supervisor UID is invalid.")
        self.observer = observer
        self.signer = signer
        self.observer_id = observer_id
        self.expected_peer_uid = expected_peer_uid
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)

    def handle_request(self, peer_uid: int, raw: bytes) -> dict[str, Any]:
        if peer_uid != self.expected_peer_uid:
            raise ObserverServiceError("Observer IPC caller UID is not the pinned supervisor identity.")
        request = _strict_json(raw)
        if set(request) != _REQUEST_FIELDS or request.get("schema_version") != 1:
            raise ObserverServiceError("Observer request schema is invalid.")
        nonce = request.get("nonce")
        attempt_id = request.get("attempt_id")
        if not isinstance(nonce, str) or not _NONCE.fullmatch(nonce):
            raise ObserverServiceError("Observer request nonce is invalid.")
        if not isinstance(attempt_id, str) or not _ATTEMPT_ID.fullmatch(attempt_id):
            raise ObserverServiceError("Observer attempt identity is invalid.")
        for field in ("netns_name", "tap_name", "cgroup_path", "jail_root"):
            if not isinstance(request.get(field), str) or not request[field] or len(request[field]) > 512:
                raise ObserverServiceError("Observer resource identity is invalid: " + field)
        netns_inode = request.get("netns_inode")
        if isinstance(netns_inode, bool) or not isinstance(netns_inode, int) or netns_inode <= 0:
            raise ObserverServiceError("Observer network namespace inode is invalid.")
        evidence = self.observer.observe(
            attempt_id=attempt_id,
            netns_name=request["netns_name"],
            tap_name=request["tap_name"],
            cgroup_path=request["cgroup_path"],
            jail_root=request["jail_root"],
            expected_netns_inode=netns_inode,
        )
        body = {
            "schema_version": 1,
            "nonce": nonce,
            "observer_id": self.observer_id,
            "attempt_id": attempt_id,
            "observed_at_ms": self.clock_ms(),
            "evidence": {
                "vm_process_absent": evidence.vm_process_absent,
                "cgroup_empty": evidence.cgroup_empty,
                "process_tree_empty": evidence.process_tree_empty,
                "network_namespace_removed": evidence.network_namespace_removed,
                "tap_device_removed": evidence.tap_device_removed,
                "writable_mounts_absent": evidence.writable_mounts_absent,
                "observer_id": self.observer_id,
                "observed_attempt_id": attempt_id,
            },
        }
        if isinstance(body["observed_at_ms"], bool) or not isinstance(body["observed_at_ms"], int) or body["observed_at_ms"] < 0:
            raise ObserverServiceError("Observer clock is invalid.")
        signature = self.signer.sign(_canonical(body))
        return {**body, "signature": base64.b64encode(signature).decode("ascii")}

    def serve_forever(self, socket_path: str, *, socket_gid: int, backlog: int = 8) -> None:
        path = Path(socket_path)
        if not path.is_absolute() or path.parent.is_symlink() or not path.parent.is_dir():
            raise ObserverServiceError("Observer socket parent must be an existing absolute directory.")
        if isinstance(socket_gid, bool) or not isinstance(socket_gid, int) or socket_gid < 0:
            raise ObserverServiceError("Observer socket group is invalid.")
        if path.exists() or path.is_symlink():
            info = path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.geteuid():
                raise ObserverServiceError("Refusing to replace an unexpected observer socket path.")
            path.unlink()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            server.bind(str(path))
            os.chown(path, -1, socket_gid)
            os.chmod(path, 0o660)
            server.listen(backlog)
            while True:
                connection, _ = server.accept()
                with connection:
                    connection.settimeout(5)
                    try:
                        _, peer_uid, _ = _peer_credentials(connection)
                        response = self.handle_request(peer_uid, _read_frame(connection))
                    except Exception:
                        response = {"error": "observer request rejected"}
                    _write_frame(connection, response)
        finally:
            server.close()
            if path.exists() and not path.is_symlink():
                path.unlink()


class ObserverAttestationClient:
    """Supervisor-side client pinned to the observer UID and Ed25519 public key."""

    def __init__(self, socket_path: str, verifier: OpenSSLEd25519, *,
                 expected_server_uid: int, expected_observer_id: str,
                 clock_ms: Callable[[], int] | None = None, max_age_ms: int = 30_000):
        if not Path(socket_path).is_absolute():
            raise ObserverServiceError("Observer socket path must be absolute.")
        if not _OBSERVER_ID.fullmatch(expected_observer_id):
            raise ObserverServiceError("Pinned observer identity is invalid.")
        if verifier.public_key is None:
            raise ObserverServiceError("Pinned observer public key is required.")
        self.socket_path = socket_path
        self.verifier = verifier
        self.expected_server_uid = expected_server_uid
        self.expected_observer_id = expected_observer_id
        self.clock_ms = clock_ms or (lambda: time.time_ns() // 1_000_000)
        self.max_age_ms = max_age_ms
        self._pending: dict[str, str] = {}

    def _exchange(self, request: dict[str, Any]) -> dict[str, Any]:
        payload = _canonical(request)
        if len(payload) > _MAX_FRAME:
            raise ObserverServiceError("Observer request exceeds its size limit.")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(5)
            client.connect(self.socket_path)
            _, server_uid, _ = _peer_credentials(client)
            if server_uid != self.expected_server_uid:
                raise ObserverServiceError("Observer server UID does not match the pinned service identity.")
            client.sendall(struct.pack("!I", len(payload)) + payload)
            response = _strict_json(_read_frame(client))
        if "error" in response:
            raise ObserverServiceError("Independent observer rejected the request.")
        return response

    def observe(self, request: Any, paths: dict[str, str]) -> tuple[TeardownEvidence, dict[str, Any]]:
        nonce = secrets.token_hex(32)
        payload = {
            "schema_version": 1,
            "nonce": nonce,
            "attempt_id": request.attempt_id,
            "netns_name": paths["netns_name"],
            "tap_name": paths["tap_name"],
            "cgroup_path": paths["cgroup_path"],
            "jail_root": paths["jail_root"],
            "netns_inode": paths["netns_inode"],
        }
        response = self._exchange(payload)
        if set(response) != {"schema_version", "nonce", "observer_id", "attempt_id", "observed_at_ms", "evidence", "signature"}:
            raise ObserverServiceError("Observer response schema is invalid.")
        signature_text = response.get("signature")
        if not isinstance(signature_text, str) or len(signature_text) > 256:
            raise ObserverServiceError("Observer signature encoding is invalid.")
        try:
            signature = base64.b64decode(signature_text, validate=True)
        except (ValueError, base64.binascii.Error) as exc:
            raise ObserverServiceError("Observer signature encoding is invalid.") from exc
        unsigned = {key: value for key, value in response.items() if key != "signature"}
        if self.verifier.verify(_canonical(unsigned), signature) is not True:
            raise ObserverServiceError("Pinned observer signature verification failed.")
        if response["schema_version"] != 1 or response["nonce"] != nonce:
            raise ObserverServiceError("Observer response nonce or schema mismatch.")
        if response["attempt_id"] != request.attempt_id or response["observer_id"] != self.expected_observer_id:
            raise ObserverServiceError("Observer response identity mismatch.")
        observed_at = response["observed_at_ms"]
        now = self.clock_ms()
        if isinstance(observed_at, bool) or not isinstance(observed_at, int) or abs(now - observed_at) > self.max_age_ms:
            raise ObserverServiceError("Observer attestation is stale or has an invalid timestamp.")
        raw_evidence = response["evidence"]
        if not isinstance(raw_evidence, dict) or set(raw_evidence) != _EVIDENCE_FIELDS:
            raise ObserverServiceError("Observer evidence schema is invalid.")
        flags = [raw_evidence[name] for name in (
            "vm_process_absent", "cgroup_empty", "process_tree_empty",
            "network_namespace_removed", "tap_device_removed", "writable_mounts_absent",
        )]
        if any(type(flag) is not bool for flag in flags):
            raise ObserverServiceError("Observer evidence flags must be booleans.")
        if raw_evidence["observer_id"] != self.expected_observer_id or raw_evidence["observed_attempt_id"] != request.attempt_id:
            raise ObserverServiceError("Observer evidence identity mismatch.")
        evidence = TeardownEvidence(*flags, self.expected_observer_id, request.attempt_id)
        self._pending[request.attempt_id] = nonce
        return evidence, response

    def verify_attestation(self, evidence: TeardownEvidence, attestation: dict[str, Any]) -> bool:
        expected_nonce = self._pending.pop(evidence.observed_attempt_id, None)
        if not expected_nonce or not isinstance(attestation, dict):
            return False
        if attestation.get("nonce") != expected_nonce or attestation.get("observer_id") != self.expected_observer_id:
            return False
        try:
            signature = base64.b64decode(attestation["signature"], validate=True)
            unsigned = {key: value for key, value in attestation.items() if key != "signature"}
        except (KeyError, TypeError, ValueError, base64.binascii.Error):
            return False
        if not self.verifier.verify(_canonical(unsigned), signature):
            return False
        return attestation.get("attempt_id") == evidence.observed_attempt_id and attestation.get("evidence") == {
            "vm_process_absent": evidence.vm_process_absent,
            "cgroup_empty": evidence.cgroup_empty,
            "process_tree_empty": evidence.process_tree_empty,
            "network_namespace_removed": evidence.network_namespace_removed,
            "tap_device_removed": evidence.tap_device_removed,
            "writable_mounts_absent": evidence.writable_mounts_absent,
            "observer_id": evidence.observer_id,
            "observed_attempt_id": evidence.observed_attempt_id,
        }


def main() -> None:
    parser = argparse.ArgumentParser(description="JARVIS independent teardown observer")
    parser.add_argument("--socket", default="/run/jarvis-observer/observer.sock")
    parser.add_argument("--observer-id", required=True)
    parser.add_argument("--private-key", required=True)
    parser.add_argument("--socket-gid", type=int, default=os.getgid())
    parser.add_argument("--expected-peer-uid", type=int, default=0)
    parser.add_argument("--cgroup-parent", default="/sys/fs/cgroup/jarvis.slice")
    parser.add_argument("--netns-root", default="/run/netns")
    parser.add_argument("--proc-root", default="/proc")
    parser.add_argument("--jailer-root", default="/srv/jailer/firecracker")
    args = parser.parse_args()
    signer = OpenSSLEd25519(private_key=args.private_key)
    observer = IndependentTeardownObserver(
        cgroup_parent=args.cgroup_parent,
        netns_root=args.netns_root,
        proc_root=args.proc_root,
        jailer_root=args.jailer_root,
        run=subprocess.run,
    )
    ObserverAttestationService(
        observer, signer, observer_id=args.observer_id,
        expected_peer_uid=args.expected_peer_uid,
    ).serve_forever(args.socket, socket_gid=args.socket_gid)


if __name__ == "__main__":
    main()
