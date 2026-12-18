"""Outbound-only broker between the Worker task queue and the local host gate.

The broker has no guest/runtime authority of its own. It accepts only a fixed
Firecracker execution task, forwards the exact bounded mission envelope to the
root-owned Unix-socket host service, and reports a receipt-bound summary.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import signal
import socket
import stat
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

_HEADER = struct.Struct("!I")
_MAX_FRAME = 128 * 1024
_MAX_GATEWAY_BODY = 128 * 1024
_MAX_RESULT_BYTES = 7_500
_DEVICE_ID = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{7,63}$")
_TOKEN = re.compile(r"^[A-Za-z0-9._~-]{32,512}$")
_SHA = re.compile(r"^[0-9a-f]{64}$")
_COMMIT = re.compile(r"^[0-9a-f]{40}$")
_PROFILE_CHECKS = {
    "python-tests": "python_tests",
    "python-compile": "python_compile",
    "worker-specialists": "worker_specialist_tests",
}


class HostBrokerError(RuntimeError):
    """A malformed, unauthenticated, or unavailable broker operation."""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, message, headers, new_url):
        # Never forward the host credential to a redirect target.
        return None


def _default_http_json(method: str, url: str, token: str,
                       payload: dict[str, Any] | None = None) -> dict[str, Any]:
    body = None if payload is None else json.dumps(
        payload, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")
    request = urllib.request.Request(
        url, data=body, method=method,
        headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Cache-Control": "no-store",
        },
    )
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=15) as response:
            raw = response.read(_MAX_GATEWAY_BODY + 1)
            if len(raw) > _MAX_GATEWAY_BODY:
                raise HostBrokerError("gateway_response_too_large")
            value = json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raise HostBrokerError("gateway_http_" + str(exc.code)) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        raise HostBrokerError("gateway_unavailable") from None
    except (UnicodeError, json.JSONDecodeError):
        raise HostBrokerError("gateway_invalid_json") from None
    if not isinstance(value, dict):
        raise HostBrokerError("gateway_response_not_object")
    return value


def _read_exact(conn: socket.socket, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = conn.recv(size - len(data))
        if not chunk:
            raise HostBrokerError("host_socket_truncated_frame")
        data.extend(chunk)
    return bytes(data)


def _unix_host_request(
    socket_path: str, payload: dict[str, Any], *, expected_peer_uid: int = 0,
) -> dict[str, Any]:
    # Pin both the socket inode owner and the kernel-authenticated server UID.
    # The host service runs as root; a same-path replacement by an untrusted
    # local process must never receive owner-approved mission envelopes.
    try:
        socket_info = Path(socket_path).lstat()
    except OSError:
        raise HostBrokerError("host_control_socket_unavailable") from None
    if (not stat.S_ISSOCK(socket_info.st_mode)
            or socket_info.st_uid != expected_peer_uid
            or stat.S_IMODE(socket_info.st_mode) != 0o660):
        raise HostBrokerError("host_control_socket_identity_rejected")
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"),
                     ensure_ascii=False, allow_nan=False).encode("utf-8")
    if not 1 <= len(raw) <= _MAX_FRAME:
        raise HostBrokerError("host_request_out_of_bounds")
    conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        conn.settimeout(10)
        conn.connect(socket_path)
        if not hasattr(socket, "SO_PEERCRED"):
            raise HostBrokerError("kernel_unix_peer_credentials_unavailable")
        credentials = conn.getsockopt(
            socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i")
        )
        _pid, peer_uid, _gid = struct.unpack("3i", credentials)
        if peer_uid != expected_peer_uid:
            raise HostBrokerError("host_control_peer_uid_rejected")
        conn.sendall(_HEADER.pack(len(raw)) + raw)
        conn.settimeout(30 * 60)
        size = _HEADER.unpack(_read_exact(conn, _HEADER.size))[0]
        if not 1 <= size <= _MAX_FRAME:
            raise HostBrokerError("host_response_out_of_bounds")
        response = json.loads(_read_exact(conn, size).decode("utf-8"))
    except HostBrokerError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise HostBrokerError("host_service_unavailable_or_invalid") from None
    finally:
        conn.close()
    if not isinstance(response, dict):
        raise HostBrokerError("host_response_not_object")
    return response


class HostBroker:
    """Poll one host-scoped queue and forward only fixed-profile requests."""

    def __init__(
        self, *, gateway_url: str, device_id: str, device_token: str,
        socket_path: str, poll_interval_seconds: float = 3.0,
        http_json: Callable[..., dict[str, Any]] = _default_http_json,
        host_request: Callable[[str, dict[str, Any]], dict[str, Any]] = _unix_host_request,
        renew_interval_seconds: float = 120.0,
    ):
        parsed = urllib.parse.urlsplit(gateway_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username
                or parsed.password or parsed.query or parsed.fragment
                or parsed.path not in ("", "/")):
            raise HostBrokerError("gateway_url_must_be_an_https_origin")
        if not _DEVICE_ID.fullmatch(device_id):
            raise HostBrokerError("invalid_host_device_id")
        if not _TOKEN.fullmatch(device_token):
            raise HostBrokerError("invalid_host_device_credential")
        if (not os.path.isabs(socket_path) or len(socket_path) > 100
                or os.path.islink(socket_path)):
            raise HostBrokerError("invalid_local_host_socket_path")
        if not 1 <= poll_interval_seconds <= 30:
            raise HostBrokerError("poll_interval_out_of_bounds")
        if not 30 <= renew_interval_seconds <= 240:
            raise HostBrokerError("lease_renew_interval_out_of_bounds")
        self.gateway_url = gateway_url.rstrip("/")
        self.device_id = device_id
        self.device_token = device_token
        self.socket_path = socket_path
        self.poll_interval_seconds = poll_interval_seconds
        self.renew_interval_seconds = renew_interval_seconds
        self.http_json = http_json
        self.host_request = host_request

    def _gateway(self, method: str, path: str,
                 payload: dict[str, Any] | None = None) -> dict[str, Any]:
        return self.http_json(
            method, self.gateway_url + path, self.device_token, payload
        )

    @staticmethod
    def _execution_request(task: dict[str, Any]) -> dict[str, Any]:
        task_id = task.get("id")
        payload = task.get("payload")
        if (not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id)
                or task.get("action") != "firecracker_execution"
                or not isinstance(payload, dict)
                or set(payload) != {"mission", "checks", "profiles", "base_revision"}):
            raise HostBrokerError("task_schema_or_action_rejected")
        mission = payload["mission"]
        checks, profiles, revision = payload["checks"], payload["profiles"], payload["base_revision"]
        if (not isinstance(mission, dict) or not isinstance(checks, list) or len(checks) != 1
                or not isinstance(profiles, list) or len(profiles) != 1
                or not all(isinstance(v, str) for v in checks + profiles)
                or _PROFILE_CHECKS.get(profiles[0]) != checks[0]
                or not isinstance(revision, str) or not _COMMIT.fullmatch(revision)):
            raise HostBrokerError("mission_profile_or_revision_rejected")

        # The broker is a schema/transport gate, not the owner-key authority.
        # The root-owned host service still performs cryptographic verification
        # with its pinned owner key before workspace bytes are read or claimed.
        mission_id = mission.get("id")
        tasks = mission.get("tasks")
        approval = mission.get("execution_approval")
        if (mission.get("approved_by_user") is not True
                or not isinstance(mission_id, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", mission_id)
                or not isinstance(tasks, list) or not 1 <= len(tasks) <= 32
                or not isinstance(approval, dict)):
            raise HostBrokerError("mission_or_owner_approval_schema_rejected")
        task_ids = [item.get("id") for item in tasks if isinstance(item, dict)]
        if (len(task_ids) != len(tasks)
                or any(not isinstance(value, str) or not re.fullmatch(
                    r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value
                ) for value in task_ids)
                or len(set(task_ids)) != len(task_ids)):
            raise HostBrokerError("mission_task_identity_rejected")
        approval_fields = {
            "schema_version", "owner_id", "mission_id", "attempt_id", "task_id",
            "workspace_digest", "fencing_token", "command_profile", "allowed_paths",
            "resource_limits", "network_policy", "issued_at_ms", "expires_at_ms",
            "signing_key_id", "signature",
        }
        if (set(approval) != approval_fields
                or isinstance(approval.get("schema_version"), bool)
                or approval.get("schema_version") != 1
                or approval.get("mission_id") != mission_id
                or approval.get("task_id") not in task_ids
                or approval.get("command_profile") != profiles[0]
                or not isinstance(approval.get("owner_id"), str) or not approval["owner_id"]
                or not isinstance(approval.get("attempt_id"), str) or not approval["attempt_id"]
                or not isinstance(approval.get("signing_key_id"), str) or not approval["signing_key_id"]
                or not isinstance(approval.get("signature"), str)
                or not 1 <= len(approval["signature"]) <= 1024
                or not isinstance(approval.get("workspace_digest"), str)
                or not _SHA.fullmatch(approval["workspace_digest"])
                or not isinstance(approval.get("fencing_token"), str)
                or not re.fullmatch(r"[0-9a-f]{64,128}", approval["fencing_token"])
                or approval.get("network_policy") != "deny_all"):
            raise HostBrokerError("owner_approval_scope_schema_rejected")
        issued, expires = approval.get("issued_at_ms"), approval.get("expires_at_ms")
        now_ms = int(time.time() * 1000)
        if (isinstance(issued, bool) or not isinstance(issued, int)
                or isinstance(expires, bool) or not isinstance(expires, int)
                or issued < 0 or expires <= issued or now_ms < issued or now_ms >= expires
                or expires - issued > 10 * 60 * 1000):
            raise HostBrokerError("owner_approval_expiry_rejected")
        allowed_paths = approval.get("allowed_paths")
        limits = approval.get("resource_limits")
        required_limits = {
            "cpu_millis", "memory_bytes", "disk_bytes", "pids",
            "wall_clock_ms", "output_bytes",
        }
        if (not isinstance(allowed_paths, list) or not 1 <= len(allowed_paths) <= 64
                or not all(isinstance(path, str) and path and len(path) <= 180
                           and not path.startswith("/") and "\\" not in path
                           and all(part not in {"", ".", ".."} for part in path.split("/"))
                           for path in allowed_paths)
                or not isinstance(limits, dict) or set(limits) != required_limits
                or not all(isinstance(value, int) and not isinstance(value, bool) and value > 0
                           for value in limits.values())):
            raise HostBrokerError("owner_approval_limits_or_paths_rejected")
        return {
            "schema_version": 1,
            "operation": "execute",
            "request_id": task_id,
            "mission": mission,
            "checks": checks,
            "profiles": profiles,
            "base_revision": revision,
        }

    @staticmethod
    def _verified_summary(response: dict[str, Any], request: dict[str, Any],
                          host_id: str) -> dict[str, Any]:
        mission_id = request["mission"].get("id")
        if (response.get("ok") is not True or response.get("status") != "verified"
                or response.get("request_id") != request["request_id"]
                or response.get("host_id") != host_id
                or response.get("mission_id") != mission_id
                or response.get("base_revision") != request["base_revision"]
                or response.get("revision") != request["base_revision"]
                or not isinstance(response.get("attempt_id"), str)
                or not response["attempt_id"]
                or not isinstance(response.get("workspace_digest"), str)
                or not _SHA.fullmatch(response["workspace_digest"])
                or response.get("checks") != request["checks"]
                or not isinstance(response.get("receipt"), dict)
                or not isinstance(response["receipt"].get("signature"), str)
                or not response["receipt"]["signature"]
                or not isinstance(response["receipt"].get("signing_key_id"), str)
                or not response["receipt"]["signing_key_id"]):
            raise HostBrokerError("host_receipt_or_identity_binding_rejected")
        # Do not copy guest stdout into the queue/event database. The signed
        # receipt and quarantine digest are the durable evidence references.
        summary = {
            "status": "verified",
            "host_id": host_id,
            "request_id": request["request_id"],
            "mission_id": mission_id,
            "attempt_id": response["attempt_id"],
            "base_revision": request["base_revision"],
            "revision": response["revision"],
            "workspace_digest": response["workspace_digest"],
            "checks": request["checks"],
            "receipt": response["receipt"],
        }
        encoded = json.dumps(summary, separators=(",", ":"), allow_nan=False).encode()
        if len(encoded) > _MAX_RESULT_BYTES:
            raise HostBrokerError("verified_receipt_exceeds_queue_result_budget")
        return summary

    def _renew_lease(self, task_id: str, claim_token: str,
                     stop: threading.Event, lost: threading.Event) -> None:
        while not stop.wait(self.renew_interval_seconds):
            try:
                result = self._gateway("POST", "/v1/device/tasks/renew", {
                    "device_id": self.device_id,
                    "task_id": task_id,
                    "claim_token": claim_token,
                })
                if result.get("ok") is not True or result.get("task_id") != task_id:
                    raise HostBrokerError("lease_renewal_rejected")
            except Exception:
                lost.set()
                return

    def run_once(self) -> bool:
        claim = self._gateway(
            "GET", "/v1/device/tasks/next?device_id=" +
            urllib.parse.quote(self.device_id, safe="")
        )
        if claim.get("ok") is not True:
            raise HostBrokerError("task_claim_rejected")
        task = claim.get("task")
        if task is None:
            return False
        if not isinstance(task, dict):
            raise HostBrokerError("claimed_task_not_object")
        task_id = task.get("id")
        claim_token = task.get("claim_token")
        if (not isinstance(task_id, str) or not _TASK_ID.fullmatch(task_id)
                or not isinstance(claim_token, str) or not 32 <= len(claim_token) <= 80):
            raise HostBrokerError("claimed_task_identity_invalid")

        stop_renewal, lease_lost = threading.Event(), threading.Event()
        renewer = threading.Thread(
            target=self._renew_lease,
            args=(task_id, claim_token, stop_renewal, lease_lost),
            name="jarvis-host-lease-renewer", daemon=True,
        )
        renewer.start()
        status, result = "failed", {"error_code": "execution_not_started"}
        try:
            request = self._execution_request(task)
            response = self.host_request(self.socket_path, request)
            if lease_lost.is_set():
                raise HostBrokerError("task_lease_lost_during_execution")
            result = self._verified_summary(response, request, self.device_id)
            status = "completed"
        except HostBrokerError as exc:
            result = {"error_code": str(exc)[:120]}
        except Exception as exc:
            result = {"error_code": "broker_internal_" + type(exc).__name__}
        finally:
            stop_renewal.set()
            renewer.join(timeout=2)

        if lease_lost.is_set():
            # A stale worker must not publish a result after losing its lease.
            return True
        acknowledgement = self._gateway("POST", "/v1/device/tasks/result", {
            "device_id": self.device_id,
            "task_id": task_id,
            "claim_token": claim_token,
            "status": status,
            "result": result,
        })
        if (acknowledgement.get("ok") is not True
                or acknowledgement.get("task_id") != task_id
                or acknowledgement.get("status") != status):
            raise HostBrokerError("task_result_not_acknowledged")
        return True

    def run_forever(self, stop: threading.Event) -> None:
        while not stop.is_set():
            try:
                had_task = self.run_once()
            except HostBrokerError:
                had_task = False
            if not had_task:
                stop.wait(self.poll_interval_seconds)


def _read_broker_config(path_text: str, *, expected_owner_uid: int = 0) -> dict[str, Any]:
    path = Path(path_text)
    if not path.is_absolute() or path.is_symlink():
        raise HostBrokerError("broker_config_path_must_be_absolute_and_non_symlinked")
    fd = None
    try:
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != expected_owner_uid
                or stat.S_IMODE(info.st_mode) not in (0o400, 0o440)
                or (stat.S_IMODE(info.st_mode) == 0o440 and info.st_gid not in (set(os.getgroups()) | {os.getegid()}))
                or info.st_size > 8192):
            raise HostBrokerError("broker_config_must_be_root_owned_private_and_bounded")
        raw = os.read(fd, 8193)
        after = os.fstat(fd)
        if (len(raw) > 8192 or (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) !=
                (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns)):
            raise HostBrokerError("broker_config_changed_or_exceeded_limit")
        config = json.loads(raw.decode("utf-8"))
    except HostBrokerError:
        raise
    except (OSError, UnicodeError, json.JSONDecodeError):
        raise HostBrokerError("broker_config_unreadable_or_malformed") from None
    finally:
        if fd is not None:
            os.close(fd)
    expected = {"schema_version", "gateway_url", "device_id", "device_token",
                "socket_path", "poll_interval_seconds"}
    if (not isinstance(config, dict) or set(config) != expected
            or config.get("schema_version") != 1
            or isinstance(config.get("schema_version"), bool)):
        raise HostBrokerError("broker_config_schema_rejected")
    return config


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    args = parser.parse_args(argv)
    try:
        config = _read_broker_config(args.config)
        broker = HostBroker(
            gateway_url=config["gateway_url"],
            device_id=config["device_id"],
            device_token=config["device_token"],
            socket_path=config["socket_path"],
            poll_interval_seconds=config["poll_interval_seconds"],
        )
        stop = threading.Event()
        signal.signal(signal.SIGTERM, lambda *_: stop.set())
        signal.signal(signal.SIGINT, lambda *_: stop.set())
        broker.run_forever(stop)
        return 0
    except HostBrokerError as exc:
        print("JARVIS host broker stopped safely: " + str(exc), file=sys.stderr)
        return 2
    except Exception as exc:
        print("JARVIS host broker stopped safely: " + type(exc).__name__, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
