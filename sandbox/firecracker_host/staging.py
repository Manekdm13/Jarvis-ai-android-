"""Symlink-resistant staging of already-validated manifest payloads on Linux."""
from __future__ import annotations

import hashlib
import os
import stat
from pathlib import Path
from typing import Any

from .protocol import ProtocolError, validate_workspace_manifest


class StagingError(RuntimeError):
    """Input bytes could not be staged into a private attempt directory."""


def stage_workspace(
    manifest: dict[str, Any],
    payloads: dict[str, bytes],
    destination: str | os.PathLike[str],
    *,
    expected_attempt_id: str,
    expected_task_id: str,
    expected_approval_scope_digest: str,
    expected_fencing_token: str,
    allowed_paths: list[str],
    expected_owner_uid: int | None = None,
) -> dict[str, Any]:
    """Write only manifest-listed regular files using dirfd + O_NOFOLLOW.

    The destination must already exist, be an empty private directory, and be
    owned by the trusted host supervisor account. This function never extracts
    archives and never follows a symlink in any path component.
    """
    checked = validate_workspace_manifest(
        manifest,
        expected_attempt_id=expected_attempt_id,
        expected_task_id=expected_task_id,
        expected_approval_scope_digest=expected_approval_scope_digest,
        expected_fencing_token=expected_fencing_token,
        allowed_paths=allowed_paths,
    )
    expected_paths = {entry["path"] for entry in checked["files"]}
    if not isinstance(payloads, dict) or set(payloads) != expected_paths:
        raise StagingError("Payload set must exactly match the validated manifest.")
    for entry in checked["files"]:
        data = payloads.get(entry["path"])
        if not isinstance(data, bytes):
            raise StagingError("Every staged payload must be immutable bytes.")
        if len(data) != entry["size"]:
            raise StagingError("Staged file size does not match its manifest entry.")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise StagingError("Staged file digest does not match its manifest entry.")

    destination_path = Path(destination)
    if not destination_path.is_absolute():
        raise StagingError("Staging destination must be an absolute trusted path.")
    try:
        if destination_path != destination_path.resolve(strict=True):
            raise StagingError("Staging destination path contains a symlink or non-canonical component.")
    except OSError as exc:
        raise StagingError("Staging destination does not exist.") from exc
    root_path = os.fspath(destination_path)
    flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0)
    try:
        root_fd = os.open(root_path, flags)
    except OSError as exc:
        raise StagingError("Staging destination is not a real directory.") from exc

    written = []
    try:
        root_stat = os.fstat(root_fd)
        owner = os.geteuid() if expected_owner_uid is None else expected_owner_uid
        if not stat.S_ISDIR(root_stat.st_mode) or root_stat.st_uid != owner:
            raise StagingError("Staging root has the wrong type or owner.")
        if stat.S_IMODE(root_stat.st_mode) & 0o077:
            raise StagingError("Staging root must not be accessible by group or other users.")
        if os.listdir(root_fd):
            raise StagingError("Staging root must be newly created and empty.")

        for entry in checked["files"]:
            parts = entry["path"].split("/")
            parent_fd = os.dup(root_fd)
            try:
                for part in parts[:-1]:
                    try:
                        os.mkdir(part, 0o700, dir_fd=parent_fd)
                    except FileExistsError:
                        pass
                    next_fd = os.open(
                        part,
                        os.O_RDONLY | getattr(os, "O_DIRECTORY", 0) | getattr(os, "O_NOFOLLOW", 0),
                        dir_fd=parent_fd,
                    )
                    os.close(parent_fd)
                    parent_fd = next_fd

                file_flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
                fd = os.open(parts[-1], file_flags, 0o600, dir_fd=parent_fd)
                try:
                    file_stat = os.fstat(fd)
                    if not stat.S_ISREG(file_stat.st_mode):
                        raise StagingError("Staging target is not a regular file.")
                    os.fchmod(fd, entry["mode"])
                    view = memoryview(payloads[entry["path"]])
                    offset = 0
                    while offset < len(view):
                        count = os.write(fd, view[offset:])
                        if count <= 0:
                            raise StagingError("Short write while staging file.")
                        offset += count
                    os.fsync(fd)
                finally:
                    os.close(fd)
                written.append(entry["path"])
            finally:
                os.close(parent_fd)
        os.fsync(root_fd)
    except OSError as exc:
        raise StagingError("Filesystem rejected secure staging: " + type(exc).__name__) from exc
    finally:
        os.close(root_fd)

    return {
        "attempt_id": checked["attempt_id"],
        "task_id": checked["task_id"],
        "workspace_digest": checked["workspace_digest"],
        "staged_paths": written,
        "total_bytes": checked["total_bytes"],
    }
