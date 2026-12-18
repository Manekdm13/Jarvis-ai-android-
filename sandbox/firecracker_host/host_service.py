"""Local-only control gate for a separately qualified Firecracker host."""
from __future__ import annotations

import argparse
import hashlib
import types
import json
import os
import re
import signal
import socket
import stat
import struct
import sys
import time
from pathlib import Path
from typing import Any, Callable

_MAX_REQUEST = 128 * 1024
_MAX_RESPONSE = 128 * 1024
_HEADER = struct.Struct("!I")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_REQUEST_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
_PROFILE_CHECKS = {
    "python-tests": "python_tests",
    "python-compile": "python_compile",
    "worker-specialists": "worker_specialist_tests",
}
_REQUIRED_QUALIFICATIONS = {
    "dedicated_kvm_host", "pinned_firecracker_and_jailer",
    "deny_all_guest_egress", "cgroup_limits_readback",
    "immutable_guest_boot_and_mtls_vsock", "independent_observer_qualified",
    "owner_approval_and_receipt_keys_protected",
    "adversarial_teardown_and_recovery_passed",
}


class HostServiceError(RuntimeError):
    """A host-control request or dependency failed closed."""


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False).encode("utf-8")


def _read_exact(conn: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise HostServiceError("Host control frame ended early.")
        data.extend(chunk)
    return bytes(data)


def _read_frame(conn: socket.socket) -> dict[str, Any]:
    size = _HEADER.unpack(_read_exact(conn, _HEADER.size))[0]
    if not 1 <= size <= _MAX_REQUEST:
        raise HostServiceError("Host control request exceeds its byte budget.")
    try:
        value = json.loads(_read_exact(conn, size).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise HostServiceError("Host control request is malformed.") from exc
    if not isinstance(value, dict):
        raise HostServiceError("Host control request must be an object.")
    return value


def _write_frame(conn: socket.socket, value: dict[str, Any]) -> None:
    payload = _canonical(value)
    if not 1 <= len(payload) <= _MAX_RESPONSE:
        raise HostServiceError("Host control response exceeds its byte budget.")
    conn.sendall(_HEADER.pack(len(payload)) + payload)


class HostQualificationGate:
    """Verify an external short-lived qualification signed by a pinned authority."""

    FIELDS = {
        "schema_version", "host_id", "issued_at_ms", "expires_at_ms",
        "host_config_sha256", "guest_manifest_sha256", "supervisor_commit",
        "observer_id", "observer_signing_key_id", "owner_id",
        "owner_signing_key_id", "receipt_signing_key_id", "qualifications",
        "signing_key_id", "signature",
    }

    def __init__(
        self, *, manifest_path: str, host_id: str, host_config_sha256: str,
        guest_manifest_sha256: str, supervisor_commit: str,
        qualification_signing_key_id: str,
        signature_verifier: Callable[[bytes, str, str], bool],
        expected_owner_uid: int = 0, now_ms: Callable[[], int] | None = None,
    ):
        path = Path(manifest_path)
        if not path.is_absolute() or path.is_symlink() or not path.is_file():
            raise HostServiceError("A signed host qualification manifest is mandatory.")
        if (not host_id or len(host_id) > 128
                or not _SHA.fullmatch(host_config_sha256)
                or not _SHA.fullmatch(guest_manifest_sha256)
                or not _COMMIT.fullmatch(supervisor_commit)
                or not qualification_signing_key_id or not callable(signature_verifier)
                or isinstance(expected_owner_uid, bool) or not isinstance(expected_owner_uid, int)
                or expected_owner_uid < 0):
            raise HostServiceError("Pinned host identity, digests, or qualification verifier are invalid.")
        self.path = path
        self.host_id = host_id
        self.host_config_sha256 = host_config_sha256
        self.guest_manifest_sha256 = guest_manifest_sha256
        self.supervisor_commit = supervisor_commit
        self.signing_key_id = qualification_signing_key_id
        self.verify_signature = signature_verifier
        self.expected_owner_uid = expected_owner_uid
        self.now_ms = now_ms or (lambda: int(time.time() * 1000))

    def require_qualified(self) -> dict[str, str]:
        fd = None
        try:
            fd = os.open(self.path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            before = os.fstat(fd)
            if (not stat.S_ISREG(before.st_mode) or before.st_uid != self.expected_owner_uid
                    or stat.S_IMODE(before.st_mode) != 0o400 or before.st_size > 32 * 1024):
                raise HostServiceError("Qualification manifest must be service-owned, mode 0400, and bounded.")
            chunks = []
            total = 0
            while True:
                chunk = os.read(fd, min(8192, 32 * 1024 + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > 32 * 1024:
                    raise HostServiceError("Qualification manifest exceeds its byte budget.")
            after = os.fstat(fd)
            if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
                after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
            ):
                raise HostServiceError("Qualification manifest changed while being read.")
            payload = json.loads(b"".join(chunks).decode("utf-8"))
        except HostServiceError:
            raise
        except (OSError, UnicodeError, json.JSONDecodeError) as exc:
            raise HostServiceError("Qualification manifest is missing, unreadable, or malformed.") from exc
        finally:
            if fd is not None:
                os.close(fd)
        if not isinstance(payload, dict) or set(payload) != self.FIELDS:
            raise HostServiceError("Qualification manifest has unknown or missing fields.")
        signature, key_id = payload.get("signature"), payload.get("signing_key_id")
        unsigned = {k: v for k, v in payload.items() if k != "signature"}
        if not isinstance(signature, str) or not signature or len(signature) > 2048 or key_id != self.signing_key_id:
            raise HostServiceError("Qualification signature or key identity is invalid.")
        try:
            valid = self.verify_signature(_canonical(unsigned), signature, self.signing_key_id)
        except Exception as exc:
            raise HostServiceError("Qualification signature verification failed.") from exc
        if valid is not True:
            raise HostServiceError("Host qualification signature is not valid.")
        issued, expires, now = payload.get("issued_at_ms"), payload.get("expires_at_ms"), self.now_ms()
        if (isinstance(issued, bool) or not isinstance(issued, int)
                or isinstance(expires, bool) or not isinstance(expires, int)
                or isinstance(now, bool) or not isinstance(now, int)
                or issued < 0 or issued > now or expires <= now or expires <= issued
                or expires - issued > 7 * 24 * 60 * 60 * 1000):
            raise HostServiceError("Host qualification is expired or outside its seven-day lifetime.")
        if (payload.get("schema_version") != 1 or isinstance(payload.get("schema_version"), bool)
                or payload.get("host_id") != self.host_id
                or payload.get("host_config_sha256") != self.host_config_sha256
                or payload.get("guest_manifest_sha256") != self.guest_manifest_sha256
                or payload.get("supervisor_commit") != self.supervisor_commit):
            raise HostServiceError("Qualification does not match this host, config, guest image, and supervisor commit.")
        observer_id = payload.get("observer_id")
        observer_key = payload.get("observer_signing_key_id")
        owner_id = payload.get("owner_id")
        owner_key = payload.get("owner_signing_key_id")
        receipt_key = payload.get("receipt_signing_key_id")
        if (not isinstance(observer_id, str) or not observer_id
                or observer_id == "host-observer-unqualified"
                or not all(isinstance(v, str) and v for v in (observer_key, owner_id, owner_key, receipt_key))
                or len({observer_key, owner_key, receipt_key, self.signing_key_id}) != 4):
            raise HostServiceError("Observer, owner, receipt, and qualification authorities must be distinct and pinned.")
        qualifications = payload.get("qualifications")
        if (not isinstance(qualifications, list)
                or any(not isinstance(v, str) for v in qualifications)
                or len(qualifications) != len(set(qualifications))
                or set(qualifications) != _REQUIRED_QUALIFICATIONS):
            raise HostServiceError("Host qualification is incomplete or contains unsupported claims.")
        return {
            "host_id": self.host_id, "observer_id": observer_id,
            "observer_signing_key_id": observer_key, "owner_id": owner_id,
            "owner_signing_key_id": owner_key, "receipt_signing_key_id": receipt_key,
            "host_config_sha256": self.host_config_sha256,
            "guest_manifest_sha256": self.guest_manifest_sha256,
            "supervisor_commit": self.supervisor_commit,
        }


class HostControlService:
    """Serial Unix-socket service; adapter factory creates a fresh supervisor per attempt."""

    def __init__(
        self, *, socket_path: str, socket_gid: int, allowed_peer_uids: set[int],
        workspace_root: str, adapter_factory: Callable[[], Callable[..., dict[str, Any]]],
        qualification_gate: HostQualificationGate, revision_provider: Callable[[], str],
        expected_owner_uid: int = 0, request_timeout_seconds: float = 10.0,
    ):
        path, root = Path(socket_path), Path(workspace_root)
        if (not path.is_absolute() or len(str(path)) > 100 or path.is_symlink()
                or not root.is_absolute() or root.is_symlink() or not root.is_dir()
                or not path.parent.is_dir() or path.parent.is_symlink()):
            raise HostServiceError("Pre-provisioned absolute host socket and workspace directories are required.")
        for item in (root, path.parent):
            info = item.stat(follow_symlinks=False)
            if (not stat.S_ISDIR(info.st_mode) or info.st_uid != expected_owner_uid
                    or stat.S_IMODE(info.st_mode) & 0o022):
                raise HostServiceError("Host workspace and socket directories must be service-owned and private.")
        if (isinstance(socket_gid, bool) or not isinstance(socket_gid, int) or socket_gid < 0
                or not isinstance(allowed_peer_uids, set) or not allowed_peer_uids
                or any(isinstance(uid, bool) or not isinstance(uid, int) or uid < 0 for uid in allowed_peer_uids)):
            raise HostServiceError("Host control peer UID/GID allowlist is invalid.")
        if not callable(adapter_factory) or not callable(revision_provider):
            raise HostServiceError("Supervisor adapter factory and revision provider are mandatory.")
        if not isinstance(qualification_gate, HostQualificationGate):
            raise HostServiceError("A signed host qualification gate is mandatory.")
        if not 0.1 <= request_timeout_seconds <= 30:
            raise HostServiceError("Request timeout is outside hard bounds.")
        self.socket_path = str(path)
        self.socket_gid = socket_gid
        self.allowed_peer_uids = frozenset(allowed_peer_uids)
        self.workspace_root = str(root.resolve(strict=True))
        self.adapter_factory = adapter_factory
        self.qualification_gate = qualification_gate
        self.revision_provider = revision_provider
        self.expected_owner_uid = expected_owner_uid
        self.request_timeout_seconds = request_timeout_seconds
        self._server: socket.socket | None = None
        self._stopping = False

    @staticmethod
    def _validate_request(value: dict[str, Any]):
        required = {"schema_version", "operation", "request_id", "mission", "checks", "profiles", "base_revision"}
        if (set(value) != required or value.get("schema_version") != 1
                or isinstance(value.get("schema_version"), bool) or value.get("operation") != "execute"):
            raise HostServiceError("Host execution request schema or operation is invalid.")
        request_id = value.get("request_id")
        mission = value.get("mission")
        if not isinstance(request_id, str) or not _REQUEST_ID.fullmatch(request_id):
            raise HostServiceError("Host execution request ID is invalid.")
        if not isinstance(mission, dict) or not isinstance(mission.get("id"), str) or not mission["id"]:
            raise HostServiceError("A mission envelope is required.")
        approval, tasks = mission.get("execution_approval"), mission.get("tasks")
        if (not isinstance(approval, dict) or not isinstance(tasks, list)
                or approval.get("mission_id") != mission["id"]
                or not isinstance(approval.get("task_id"), str)
                or approval["task_id"] not in {t.get("id") for t in tasks if isinstance(t, dict)}):
            raise HostServiceError("Direct owner approval must bind this mission to one of its tasks.")
        checks, profiles = value.get("checks"), value.get("profiles")
        if (not isinstance(checks, list) or len(checks) != 1
                or not isinstance(profiles, list) or len(profiles) != 1
                or not all(isinstance(v, str) for v in checks + profiles)
                or _PROFILE_CHECKS.get(profiles[0]) != checks[0]
                or approval.get("command_profile") != profiles[0]):
            raise HostServiceError("Check does not match one of the three fixed guest profiles.")
        revision = value.get("base_revision")
        if not isinstance(revision, str) or not _COMMIT.fullmatch(revision):
            raise HostServiceError("A full source revision is required.")
        return request_id, mission, list(checks), list(profiles), revision

    def handle_payload(self, value: dict[str, Any]) -> dict[str, Any]:
        request_id, mission, checks, profiles, revision = self._validate_request(value)
        qualification = self.qualification_gate.require_qualified()
        current_revision = self.revision_provider()
        if not isinstance(current_revision, str) or not _COMMIT.fullmatch(current_revision):
            raise HostServiceError("Host repository revision is unavailable.")
        if current_revision != revision:
            raise HostServiceError("Owner-approved source revision differs from the host checkout.")
        adapter = self.adapter_factory()
        if not callable(adapter):
            raise HostServiceError("Qualified supervisor adapter is unavailable.")
        result = adapter(target=self.workspace_root, mission=mission, checks=checks,
                         profiles=profiles, base_revision=revision)
        if (not isinstance(result, dict) or result.get("state") != "verified"
                or result.get("mission_id") != mission["id"]
                or result.get("base_revision") != revision or result.get("revision") != revision
                or not isinstance(result.get("attempt_id"), str)
                or not isinstance(result.get("workspace_digest"), str)
                or not _SHA.fullmatch(result["workspace_digest"])
                or result.get("checks") != checks or not isinstance(result.get("receipt"), dict)
                or not isinstance(result.get("results"), list) or len(result["results"]) != 1):
            raise HostServiceError("Supervisor did not return complete verified evidence.")
        entry = result["results"][0]
        if (not isinstance(entry, dict) or entry.get("profile") != profiles[0]
                or entry.get("check") != checks[0] or entry.get("exit_code") != 0
                or not isinstance(entry.get("output"), str)
                or len(entry["output"].encode("utf-8")) > 64 * 1024):
            raise HostServiceError("Guest result does not match the approved fixed profile.")
        response = {
            "ok": True, "status": "verified", "request_id": request_id,
            "host_id": qualification["host_id"], "attempt_id": result["attempt_id"],
            "mission_id": result["mission_id"], "base_revision": revision,
            "revision": result["revision"], "workspace_digest": result["workspace_digest"],
            "checks": checks, "results": result["results"], "receipt": result["receipt"],
        }
        if len(_canonical(response)) > _MAX_RESPONSE:
            raise HostServiceError("Verified response exceeds the host control byte budget.")
        return response

    def _handle_connection(self, conn: socket.socket) -> None:
        conn.settimeout(self.request_timeout_seconds)
        if not hasattr(socket, "SO_PEERCRED"):
            raise HostServiceError("Kernel peer credential checks are unavailable.")
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        _pid, uid, _gid = struct.unpack("3i", creds)
        if uid not in self.allowed_peer_uids:
            raise HostServiceError("Unix socket peer UID is not authorized.")
        _write_frame(conn, self.handle_payload(_read_frame(conn)))

    def stop(self) -> None:
        """Stop accepting new local requests; an in-flight attempt is not detached."""
        self._stopping = True
        if self._server is not None:
            self._server.close()

    def serve_forever(self) -> None:
        if os.geteuid() != 0:
            raise HostServiceError("Dedicated Firecracker service must run as its provisioned root service.")
        path = Path(self.socket_path)
        if path.exists() or path.is_symlink():
            raise HostServiceError("Refusing to replace an existing host control socket.")
        self.qualification_gate.require_qualified()
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._server = server
        try:
            server.bind(self.socket_path)
            os.chmod(self.socket_path, 0o660)
            os.chown(self.socket_path, self.expected_owner_uid, self.socket_gid)
            server.listen(4)
            server.settimeout(1.0)
            while not self._stopping:
                try:
                    conn, _ = server.accept()
                except socket.timeout:
                    self.qualification_gate.require_qualified()
                    continue
                except OSError:
                    if self._stopping:
                        break
                    raise
                with conn:
                    try:
                        self._handle_connection(conn)
                    except (HostServiceError, OSError, ValueError, KeyError, TypeError):
                        continue
        finally:
            self._server = None
            server.close()
            try:
                os.unlink(self.socket_path)
            except OSError:
                pass


def _read_root_config(path_text: str, *, expected_owner_uid: int = 0) -> tuple[dict[str, Any], str]:
    path = Path(path_text)
    if not path.is_absolute() or path.is_symlink():
        raise HostServiceError("Host service config path must be absolute and non-symlinked.")
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_owner_uid
                or stat.S_IMODE(info.st_mode) != 0o400 or info.st_size > 32 * 1024):
            raise HostServiceError("Host service config must be root-owned, mode 0400, and bounded.")
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, min(8192, 32 * 1024 + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > 32 * 1024:
                raise HostServiceError("Host service config exceeds its byte budget.")
        after = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            raise HostServiceError("Host service config changed while being read.")
        value = json.loads(b"".join(chunks).decode("utf-8"))
    except HostServiceError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise HostServiceError("Host service config is unreadable or malformed.") from exc
    finally:
        if fd is not None:
            os.close(fd)
    expected = {
        "schema_version", "host_id", "socket_path", "socket_gid",
        "allowed_peer_uids", "runtime_factory_path", "runtime_factory_sha256",
    }
    if (not isinstance(value, dict) or set(value) != expected
            or value.get("schema_version") != 1 or isinstance(value.get("schema_version"), bool)):
        raise HostServiceError("Host service config has unknown or missing fields.")
    if (not isinstance(value.get("host_id"), str) or not value["host_id"]
            or len(value["host_id"]) > 128
            or not isinstance(value.get("allowed_peer_uids"), list)
            or not value["allowed_peer_uids"] or len(value["allowed_peer_uids"]) > 16
            or not isinstance(value.get("runtime_factory_sha256"), str)
            or not _SHA.fullmatch(value["runtime_factory_sha256"])):
        raise HostServiceError("Host service config values are invalid.")
    if any(isinstance(uid, bool) or not isinstance(uid, int) or uid < 0 for uid in value["allowed_peer_uids"]):
        raise HostServiceError("Host service peer UID list is invalid.")
    return value, hashlib.sha256(b"".join(chunks)).hexdigest()


def _load_runtime_factory(
    path_text: str,
    expected_sha256: str,
    *,
    trusted_root: str = "/opt/jarvis-host",
    expected_owner_uid: int = 0,
):
    path = Path(path_text)
    root = Path(trusted_root)
    if not root.is_absolute() or root.is_symlink() or not root.is_dir():
        raise HostServiceError("Runtime factory trust root must be a provisioned real directory.")
    root_info = root.stat(follow_symlinks=False)
    if (not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != expected_owner_uid
            or stat.S_IMODE(root_info.st_mode) & 0o022):
        raise HostServiceError("Runtime factory trust root must be owner-controlled and not group/world writable.")
    try:
        relative = path.relative_to(root)
    except ValueError as exc:
        raise HostServiceError("Runtime factory must be beneath its pinned trust root.") from exc
    if (not path.is_absolute() or not relative.parts
            or any(part in {"", ".", ".."} for part in relative.parts)):
        raise HostServiceError("Runtime factory path is invalid.")
    directory = root
    for part in relative.parts[:-1]:
        directory = directory / part
        try:
            info = directory.stat(follow_symlinks=False)
        except OSError as exc:
            raise HostServiceError("Runtime factory parent directory is unavailable.") from exc
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or info.st_uid != expected_owner_uid or stat.S_IMODE(info.st_mode) & 0o022):
            raise HostServiceError("Runtime factory parent directories must be owner-controlled real directories.")
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_owner_uid
                or info.st_mode & 0o022 or info.st_size > 256 * 1024):
            raise HostServiceError("Runtime factory must be a bounded owner-controlled non-writable file.")
        chunks, total = [], 0
        while True:
            chunk = os.read(fd, min(8192, 256 * 1024 + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
            if total > 256 * 1024:
                raise HostServiceError("Runtime factory exceeds its byte budget.")
        content = b"".join(chunks)
        after = os.fstat(fd)
        if (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) != (
            after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
        ):
            raise HostServiceError("Runtime factory changed while being read.")
    except HostServiceError:
        raise
    except OSError as exc:
        raise HostServiceError("Runtime factory could not be opened safely.") from exc
    finally:
        if fd is not None:
            os.close(fd)
    if not isinstance(expected_sha256, str) or not _SHA.fullmatch(expected_sha256):
        raise HostServiceError("Pinned runtime factory digest is invalid.")
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise HostServiceError("Runtime factory digest differs from the root-owned service config.")
    # Execute the exact verified bytes, rather than reopening the file through
    # an import loader after the digest check.
    module = types.ModuleType("jarvis_pinned_host_runtime_factory")
    module.__file__ = str(path)
    try:
        code = compile(content, str(path), "exec", dont_inherit=True)
        exec(code, module.__dict__)
    except Exception as exc:
        raise HostServiceError("Pinned runtime factory failed to load.") from exc
    factory = getattr(module, "create_runtime", None)
    if not callable(factory):
        raise HostServiceError("Runtime factory must export create_runtime(config).")
    return factory

def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    try:
        if os.geteuid() != 0:
            raise HostServiceError("Dedicated Firecracker host service must start as its provisioned root identity.")
        config, config_sha256 = _read_root_config(args.config)
        factory = _load_runtime_factory(config["runtime_factory_path"], config["runtime_factory_sha256"])
        runtime_config = {**config, "service_config_sha256": config_sha256}
        runtime = factory(runtime_config)
        if not isinstance(runtime, dict) or set(runtime) != {
            "workspace_root", "adapter_factory", "qualification_gate", "revision_provider"
        }:
            raise HostServiceError("Runtime factory returned an invalid dependency set.")
        gate = runtime["qualification_gate"]
        if (not isinstance(gate, HostQualificationGate)
                or gate.host_id != config["host_id"]
                or gate.host_config_sha256 != config_sha256):
            raise HostServiceError(
                "Runtime factory qualification identity must match the exact loaded service-config digest and pinned host ID."
            )
        service = HostControlService(
            socket_path=config["socket_path"],
            socket_gid=config["socket_gid"],
            allowed_peer_uids=set(config["allowed_peer_uids"]),
            workspace_root=runtime["workspace_root"],
            adapter_factory=runtime["adapter_factory"],
            qualification_gate=gate,
            revision_provider=runtime["revision_provider"],
            expected_owner_uid=0,
        )
        signal.signal(signal.SIGTERM, lambda *_: service.stop())
        signal.signal(signal.SIGINT, lambda *_: service.stop())
        service.serve_forever()
        return 0
    except HostServiceError as exc:
        print("JARVIS host service refused startup or stopped safely: " + str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print("JARVIS host service refused startup: " + type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
