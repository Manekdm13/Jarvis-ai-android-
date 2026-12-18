"""Authenticated client for the separately credentialed teardown observer."""
from __future__ import annotations

import json
import re
import secrets
import socket
import struct
from pathlib import Path
from typing import Any, Callable

from .supervisor import AttemptRequest, TeardownEvidence
from .observer_service import ObserverServiceError

_HEADER = struct.Struct("!I")
_MAX_FRAME = 8192
_EVIDENCE_FIELDS = {
    "vm_process_absent", "cgroup_empty", "process_tree_empty",
    "network_namespace_removed", "tap_device_removed", "writable_mounts_absent",
    "observed_attempt_id",
}


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def _read_exact(sock: socket.socket, count: int) -> bytes:
    result = bytearray()
    while len(result) < count:
        part = sock.recv(count - len(result))
        if not part:
            raise ObserverServiceError("Observer IPC response ended early.")
        result.extend(part)
    return bytes(result)


class ObserverUnixClient:
    """Request signed teardown evidence; never treats unsigned booleans as proof."""

    def __init__(
        self,
        *,
        socket_path: str = "/run/jarvis-observer/observer.sock",
        expected_observer_id: str,
        expected_signing_key_id: str,
        signature_verifier: Callable[[bytes, str, str], bool],
        timeout_seconds: float = 5.0,
    ):
        path = Path(socket_path)
        if not path.is_absolute() or len(str(path)) > 100 or path.is_symlink():
            raise ObserverServiceError("Observer IPC path is invalid.")
        if (not isinstance(expected_observer_id, str)
                or not re.fullmatch(r"jarvis-host-observer-[a-z0-9-]{8,32}", expected_observer_id)
                or not expected_signing_key_id or not callable(signature_verifier)):
            raise ObserverServiceError("A deployment-specific pinned observer identity and signature verifier are required.")
        if not 0.1 <= timeout_seconds <= 30:
            raise ObserverServiceError("Observer IPC timeout is outside hard bounds.")
        self.socket_path = str(path)
        self.expected_observer_id = expected_observer_id
        self.expected_signing_key_id = expected_signing_key_id
        self.signature_verifier = signature_verifier
        self.timeout_seconds = timeout_seconds

    def observe(self, request: AttemptRequest, paths: dict[str, Any]) -> tuple[TeardownEvidence, dict[str, Any]]:
        vm_pid = paths.get("vm_pid") if isinstance(paths, dict) else None
        vm_start_ticks = paths.get("vm_start_time_ticks") if isinstance(paths, dict) else None
        netns_inode = paths.get("netns_inode") if isinstance(paths, dict) else None
        mount_namespace_inode = paths.get("mount_namespace_inode") if isinstance(paths, dict) else None
        if (isinstance(vm_pid, bool) or not isinstance(vm_pid, int) or vm_pid <= 0
                or isinstance(vm_start_ticks, bool) or not isinstance(vm_start_ticks, int)
                or vm_start_ticks <= 0
                or isinstance(netns_inode, bool) or not isinstance(netns_inode, int) or netns_inode <= 0
                or isinstance(mount_namespace_inode, bool) or not isinstance(mount_namespace_inode, int)
                or mount_namespace_inode <= 0):
            raise ObserverServiceError("Pinned VM PID/start-time and network/mount namespace identities are mandatory.")
        nonce = secrets.token_hex(32)
        payload = {
            "schema_version": 2,
            "attempt_id": request.attempt_id,
            "netns_name": paths["netns_name"],
            "netns_inode": netns_inode,
            "mount_namespace_inode": mount_namespace_inode,
            "tap_name": paths["tap_name"],
            "cgroup_path": paths["cgroup_path"],
            "jail_root": paths["jail_root"],
            "vm_pid": paths["vm_pid"],
            "vm_start_time_ticks": paths["vm_start_time_ticks"],
            "nonce": nonce,
        }
        raw = _canonical(payload)
        if len(raw) > _MAX_FRAME:
            raise ObserverServiceError("Observer request exceeds its byte budget.")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(self.timeout_seconds)
            conn.connect(self.socket_path)
            conn.sendall(_HEADER.pack(len(raw)) + raw)
            size = _HEADER.unpack(_read_exact(conn, _HEADER.size))[0]
            if not 1 <= size <= _MAX_FRAME:
                raise ObserverServiceError("Observer response frame is outside the byte budget.")
            response = json.loads(_read_exact(conn, size).decode("utf-8"))
        required = {"schema_version", "observer_id", "nonce", "attempt_id", "vm_pid", "vm_start_time_ticks", "netns_inode", "mount_namespace_inode", "evidence", "signing_key_id", "signature"}
        if not isinstance(response, dict) or set(response) != required:
            raise ObserverServiceError("Observer response schema is invalid.")
        evidence_value = response["evidence"]
        if not isinstance(evidence_value, dict) or set(evidence_value) != _EVIDENCE_FIELDS:
            raise ObserverServiceError("Observer evidence schema is invalid.")
        for field in _EVIDENCE_FIELDS - {"observed_attempt_id"}:
            if not isinstance(evidence_value[field], bool):
                raise ObserverServiceError("Observer evidence contains a non-boolean state.")
        if (isinstance(response["schema_version"], bool) or not isinstance(response["schema_version"], int)
                or response["schema_version"] != 2 or response["observer_id"] != self.expected_observer_id
                or response["signing_key_id"] != self.expected_signing_key_id
                or response["nonce"] != nonce or response["attempt_id"] != request.attempt_id
                or response["vm_pid"] != paths["vm_pid"]
                or response["vm_start_time_ticks"] != paths["vm_start_time_ticks"]
                or response["netns_inode"] != netns_inode
                or response["mount_namespace_inode"] != mount_namespace_inode
                or evidence_value["observed_attempt_id"] != request.attempt_id
                or not isinstance(response["signature"], str)):
            raise ObserverServiceError("Observer response identity, nonce, or key mismatch.")
        evidence = TeardownEvidence(
            evidence_value["vm_process_absent"], evidence_value["cgroup_empty"],
            evidence_value["process_tree_empty"], evidence_value["network_namespace_removed"],
            evidence_value["tap_device_removed"], evidence_value["writable_mounts_absent"],
            response["observer_id"], evidence_value["observed_attempt_id"],
        )
        attestation = dict(response)
        return evidence, attestation

    def verify(self, evidence: TeardownEvidence, attestation: dict[str, Any]) -> bool:
        if not isinstance(attestation, dict):
            return False
        unsigned = {key: value for key, value in attestation.items() if key not in {"signature", "signing_key_id"}}
        try:
            if (isinstance(attestation.get("schema_version"), bool)
                    or attestation.get("schema_version") != 2
                    or attestation.get("observer_id") != self.expected_observer_id
                    or attestation.get("signing_key_id") != self.expected_signing_key_id
                    or attestation.get("attempt_id") != evidence.observed_attempt_id
                    or isinstance(attestation.get("vm_pid"), bool)
                    or not isinstance(attestation.get("vm_pid"), int) or attestation["vm_pid"] <= 0
                    or isinstance(attestation.get("vm_start_time_ticks"), bool)
                    or not isinstance(attestation.get("vm_start_time_ticks"), int)
                    or attestation["vm_start_time_ticks"] <= 0
                    or isinstance(attestation.get("netns_inode"), bool)
                    or not isinstance(attestation.get("netns_inode"), int) or attestation["netns_inode"] <= 0
                    or isinstance(attestation.get("mount_namespace_inode"), bool)
                    or not isinstance(attestation.get("mount_namespace_inode"), int)
                    or attestation["mount_namespace_inode"] <= 0
                    or unsigned.get("evidence") != {
                        "vm_process_absent": evidence.vm_process_absent,
                        "cgroup_empty": evidence.cgroup_empty,
                        "process_tree_empty": evidence.process_tree_empty,
                        "network_namespace_removed": evidence.network_namespace_removed,
                        "tap_device_removed": evidence.tap_device_removed,
                        "writable_mounts_absent": evidence.writable_mounts_absent,
                        "observed_attempt_id": evidence.observed_attempt_id,
                    }):
                return False
            signature = attestation.get("signature")
            return isinstance(signature, str) and self.signature_verifier(
                _canonical(unsigned), signature, self.expected_signing_key_id
            ) is True
        except (TypeError, ValueError):
            return False
