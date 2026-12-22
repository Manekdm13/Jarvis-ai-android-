"""Host-side immutable quarantine and decoder for bounded guest test output."""
from __future__ import annotations

import base64
import hashlib
import os
import re
import stat
from pathlib import Path
from typing import Any


class OutputQuarantineError(RuntimeError):
    """Guest output could not be quarantined or verified safely."""


_ATTEMPT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_MAX_OUTPUT_BYTES = 64 * 1024
_PROFILE_CHECKS = {
    "python-tests": "python_tests",
    "python-compile": "python_compile",
    "worker-specialists": "worker_specialist_tests",
}


class OutputQuarantiner:
    """Persist one bounded guest response under a private host-owned evidence root."""

    def __init__(self, root: str, *, expected_owner_uid: int = 0):
        path = Path(root)
        if not path.is_absolute() or path.is_symlink() or not path.is_dir():
            raise OutputQuarantineError("Output quarantine root must be an absolute real directory.")
        info = path.stat(follow_symlinks=False)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != expected_owner_uid
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise OutputQuarantineError("Output quarantine root ownership or permissions are unsafe.")
        self.root = path.resolve(strict=True)
        self.expected_owner_uid = expected_owner_uid

    def __call__(self, request: Any, result: dict[str, Any]) -> dict[str, Any]:
        attempt_id = getattr(request, "attempt_id", None)
        task_id = getattr(request, "task_id", None)
        workspace_digest = getattr(request, "workspace_digest", None)
        command_profile = getattr(request, "command_profile", None)
        limits = getattr(request, "limits", None)
        if (not isinstance(attempt_id, str) or not _ATTEMPT_ID.fullmatch(attempt_id)
                or not isinstance(task_id, str) or not task_id
                or not isinstance(workspace_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", workspace_digest)
                or command_profile not in _PROFILE_CHECKS
                or not isinstance(limits, dict)
                or isinstance(limits.get("output_bytes"), bool)
                or not isinstance(limits.get("output_bytes"), int)
                or limits["output_bytes"] <= 0):
            raise OutputQuarantineError("Output request identity, approved budget, or fixed guest profile is invalid.")
        if not isinstance(result, dict):
            raise OutputQuarantineError("Guest output response must be an object.")
        required = {"schema_version", "attempt_id", "exit_code", "output_bytes", "output_sha256", "output_b64"}
        if set(result) != required or result.get("schema_version") != 1 or result.get("attempt_id") != attempt_id:
            raise OutputQuarantineError("Guest output response schema or attempt identity mismatch.")
        exit_code = result["exit_code"]
        output_bytes = result["output_bytes"]
        encoded = result["output_b64"]
        digest = result["output_sha256"]
        if (isinstance(exit_code, bool) or not isinstance(exit_code, int) or not 0 <= exit_code <= 255
                or isinstance(output_bytes, bool) or not isinstance(output_bytes, int)
                or not 0 <= output_bytes <= min(_MAX_OUTPUT_BYTES, limits["output_bytes"])
                or not isinstance(encoded, str) or len(encoded) > 4 * ((_MAX_OUTPUT_BYTES + 2) // 3)
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise OutputQuarantineError("Guest output exceeds its hard bounds.")
        try:
            payload = base64.b64decode(encoded, validate=True)
            output_text = payload.decode("utf-8", errors="strict")
        except (ValueError, UnicodeError) as exc:
            raise OutputQuarantineError("Guest test output is not canonical base64 UTF-8.") from exc
        actual_digest = hashlib.sha256(payload).hexdigest()
        if len(payload) != output_bytes or actual_digest != digest:
            raise OutputQuarantineError("Guest output length or digest mismatch.")

        attempt_dir = self.root / attempt_id
        try:
            os.mkdir(attempt_dir, 0o700)
        except FileExistsError as exc:
            raise OutputQuarantineError("Attempt output quarantine already exists; refusing overwrite.") from exc
        except OSError as exc:
            raise OutputQuarantineError("Unable to create private attempt output directory.") from exc
        os.chmod(attempt_dir, 0o700, follow_symlinks=False)
        if attempt_dir.is_symlink() or attempt_dir.stat(follow_symlinks=False).st_uid != self.expected_owner_uid:
            raise OutputQuarantineError("Attempt output directory ownership changed.")
        output_path = attempt_dir / "stdout.bin"
        fd = None
        try:
            fd = os.open(
                output_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0),
                0o600,
            )
            offset = 0
            while offset < len(payload):
                written = os.write(fd, payload[offset:])
                if written <= 0:
                    raise OSError("short write while persisting guest output")
                offset += written
            os.fsync(fd)
            os.fchmod(fd, 0o400)
            os.close(fd)
            fd = None
        except OSError as exc:
            try:
                output_path.unlink()
            except OSError:
                pass
            raise OutputQuarantineError("Unable to persist immutable guest output.") from exc
        finally:
            if fd is not None:
                os.close(fd)
        return {
            "attempt_id": attempt_id,
            "task_id": task_id,
            "workspace_digest": workspace_digest,
            "command_profile": command_profile,
            "exit_code": exit_code,
            "output_bytes": output_bytes,
            "output_sha256": actual_digest,
            "output_text": output_text,
            "output_path": str(output_path),
            "quarantined": True,
        }

    def decode_for_workspace(
        self,
        *,
        output: dict[str, Any],
        request: Any,
        mission: dict[str, Any],
        checks: list[str],
        profiles: list[str],
        base_revision: str,
    ) -> dict[str, Any]:
        if (not isinstance(checks, list) or len(checks) != 1
                or not isinstance(profiles, list) or len(profiles) != 1):
            raise OutputQuarantineError("Exactly one fixed guest profile and its check are required.")
        profile = profiles[0]
        expected_check = _PROFILE_CHECKS.get(profile)
        if expected_check is None or checks != [expected_check]:
            raise OutputQuarantineError("Guest validation check does not match its fixed profile.")
        attempt_id = getattr(request, "attempt_id", None)
        expected_path = self.root / str(attempt_id) / "stdout.bin"
        supplied_path = output.get("output_path") if isinstance(output, dict) else None
        if (not isinstance(output, dict)
                or supplied_path != str(expected_path)
                or output.get("attempt_id") != attempt_id
                or output.get("task_id") != getattr(request, "task_id", None)
                or output.get("workspace_digest") != getattr(request, "workspace_digest", None)
                or output.get("command_profile") != profile
                or getattr(request, "command_profile", None) != profile):
            raise OutputQuarantineError("Output path, profile, or manifest identity does not match the request.")
        root_fd = attempt_fd = output_fd = None
        try:
            root_fd = os.open(
                self.root, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0),
            )
            attempt_fd = os.open(
                str(attempt_id), os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
                | getattr(os, "O_NOFOLLOW", 0), dir_fd=root_fd,
            )
            dir_info = os.fstat(attempt_fd)
            if (not stat.S_ISDIR(dir_info.st_mode) or dir_info.st_uid != self.expected_owner_uid
                    or stat.S_IMODE(dir_info.st_mode) != 0o700):
                raise OutputQuarantineError("Attempt quarantine directory ownership or mode is unsafe.")
            output_fd = os.open(
                "stdout.bin", os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0),
                dir_fd=attempt_fd,
            )
            info = os.fstat(output_fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != self.expected_owner_uid
                    or stat.S_IMODE(info.st_mode) != 0o400 or info.st_size > _MAX_OUTPUT_BYTES):
                raise OutputQuarantineError("Quarantined output artifact ownership or mode is unsafe.")
            chunks = []
            total = 0
            while True:
                chunk = os.read(output_fd, min(8192, _MAX_OUTPUT_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > _MAX_OUTPUT_BYTES:
                    raise OutputQuarantineError("Quarantined output artifact exceeds its byte budget.")
            payload = b"".join(chunks)
        except OSError as exc:
            raise OutputQuarantineError("Quarantined output artifact could not be opened safely.") from exc
        finally:
            for descriptor in (output_fd, attempt_fd, root_fd):
                if descriptor is not None:
                    os.close(descriptor)
        digest = hashlib.sha256(payload).hexdigest()
        if (digest != output.get("output_sha256")
                or len(payload) != output.get("output_bytes")):
            raise OutputQuarantineError("Quarantined output artifact digest or length changed.")
        text = payload.decode("utf-8", errors="strict")
        if text != output.get("output_text"):
            raise OutputQuarantineError("Decoded output differs from the immutable quarantine artifact.")
        return {
            "mission_id": mission["id"],
            "base_revision": base_revision,
            "revision": base_revision,
            "workspace_digest": request.workspace_digest,
            "checks": list(checks),
            "results": [{
                "check": expected_check,
                "profile": profile,
                "exit_code": output["exit_code"],
                "output": text,
            }],
        }
