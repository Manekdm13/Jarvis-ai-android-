"""Build exact staged workspace requests from direct owner-signed approvals."""
from __future__ import annotations

import hashlib
import os
import re
import stat
import time
from pathlib import Path
from typing import Any, Callable

from .approval import approval_scope_digest, verify_owner_approval
from .protocol import (
    ProtocolError,
    _MAX_FILE_BYTES,
    _MAX_TOTAL_BYTES,
    _safe_relative_path,
    validate_workspace_manifest,
    workspace_manifest_digest,
)
from .supervisor import AttemptRequest


class WorkspaceRequestBuilderError(RuntimeError):
    """Owner-approved workspace request could not be safely constructed."""


_IGNORED_DIRS = {".git", "__pycache__", ".venv", "venv", "node_modules", ".gradle", "build"}
_RESOURCE_LIMIT_KEYS = {
    "cpu_millis", "memory_bytes", "disk_bytes", "pids", "wall_clock_ms", "output_bytes",
}
_MAX_SNAPSHOT_FILES = 2_000
_MAX_SNAPSHOT_DIRECTORIES = 10_000


class OwnerApprovedWorkspaceRequestBuilder:
    """Snapshot only owner-approved paths, bind their digest, then register the signed grant."""

    def __init__(
        self,
        *,
        ledger: Any,
        expected_owner_id: str,
        expected_signing_key_id: str,
        signature_verifier: Callable[[bytes, str, str], bool],
        now_ms: Callable[[], int] | None = None,
        allowed_command_profiles: set[str] | None = None,
    ):
        if ledger is None or not callable(signature_verifier):
            raise ValueError("A durable attempt ledger and pinned owner signature verifier are mandatory.")
        if not expected_owner_id or not expected_signing_key_id:
            raise ValueError("Pinned owner and signing-key identities are mandatory.")
        self.ledger = ledger
        self.expected_owner_id = expected_owner_id
        self.expected_signing_key_id = expected_signing_key_id
        self.signature_verifier = signature_verifier
        self.now_ms = now_ms or (lambda: int(time.time() * 1000))
        self.allowed_command_profiles = allowed_command_profiles or {"python-tests", "python-compile", "worker-specialists"}

    @staticmethod
    def _read_regular_file(path: Path, *, root: Path) -> tuple[bytes, int]:
        try:
            relative = path.relative_to(root).as_posix()
        except ValueError as exc:
            raise WorkspaceRequestBuilderError("Approved workspace file is outside the pinned root.") from exc
        try:
            relative = _safe_relative_path(relative)
        except ProtocolError as exc:
            raise WorkspaceRequestBuilderError("Approved workspace file path is not canonical.") from exc
        if not all(hasattr(os, name) for name in ("O_NOFOLLOW", "O_DIRECTORY")):
            raise WorkspaceRequestBuilderError("Safe descriptor-relative workspace reads are unavailable.")
        flags = os.O_RDONLY | getattr(os, "O_CLOEXEC", 0) | os.O_NOFOLLOW
        directory_flags = flags | os.O_DIRECTORY
        root_fd = parent_fd = file_fd = None
        try:
            root_fd = os.open(root, directory_flags)
            parent_fd = root_fd
            parts = relative.split("/")
            for component in parts[:-1]:
                child_fd = os.open(component, directory_flags, dir_fd=parent_fd)
                if parent_fd != root_fd:
                    os.close(parent_fd)
                parent_fd = child_fd
            file_fd = os.open(
                parts[-1], flags | getattr(os, "O_NONBLOCK", 0), dir_fd=parent_fd
            )
            opened = os.fstat(file_fd)
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise WorkspaceRequestBuilderError("Approved workspace contains a non-regular file, symlink, or hardlink.")
            if opened.st_mode & 0o022:
                raise WorkspaceRequestBuilderError("Approved workspace file is writable by others.")
            if opened.st_size < 0 or opened.st_size > _MAX_FILE_BYTES:
                raise WorkspaceRequestBuilderError("Approved workspace file exceeds the per-file byte budget.")
            chunks = []
            total = 0
            while True:
                chunk = os.read(file_fd, min(1024 * 1024, _MAX_FILE_BYTES + 1 - total))
                if not chunk:
                    break
                chunks.append(chunk)
                total += len(chunk)
                if total > _MAX_FILE_BYTES:
                    raise WorkspaceRequestBuilderError("Approved workspace file exceeded its read budget.")
            after = os.fstat(file_fd)
            if ((opened.st_dev, opened.st_ino, opened.st_size, opened.st_mtime_ns, opened.st_ctime_ns)
                    != (after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns, after.st_ctime_ns)
                    or total != after.st_size):
                raise WorkspaceRequestBuilderError("Workspace file changed while being snapshotted.")
            payload = b"".join(chunks)
            mode = 0o755 if after.st_mode & 0o111 else 0o644
            return payload, mode
        except WorkspaceRequestBuilderError:
            raise
        except OSError as exc:
            raise WorkspaceRequestBuilderError(
                "Approved workspace path contains a symlink, changed during access, or is unavailable."
            ) from exc
        finally:
            if file_fd is not None:
                os.close(file_fd)
            if parent_fd is not None and parent_fd != root_fd:
                os.close(parent_fd)
            if root_fd is not None:
                os.close(root_fd)

    def _snapshot(
        self, target: str, allowed_paths: list[str], disk_budget: int
    ) -> tuple[dict[str, Any], dict[str, bytes]]:
        root_path = Path(target)
        if not root_path.is_absolute() or root_path.is_symlink() or not root_path.is_dir():
            raise WorkspaceRequestBuilderError("Workspace target must be an absolute real directory.")
        root = root_path.resolve(strict=True)
        normalized_allowed = [_safe_relative_path(item).rstrip("/") for item in allowed_paths]
        payloads: dict[str, bytes] = {}
        entries: list[dict[str, Any]] = []
        seen: set[str] = set()
        total = 0
        visited_directories = 0

        def add_file(path: Path) -> None:
            nonlocal total
            relative = path.relative_to(root).as_posix()
            relative = _safe_relative_path(relative)
            key = relative.casefold()
            if key in seen:
                return
            if len(entries) >= _MAX_SNAPSHOT_FILES:
                raise WorkspaceRequestBuilderError("Approved workspace exceeds the file-count safety limit.")
            payload, mode = self._read_regular_file(path, root=root)
            total += len(payload)
            if total > min(disk_budget, _MAX_TOTAL_BYTES):
                raise WorkspaceRequestBuilderError("Approved workspace exceeds its signed staging budget.")
            seen.add(key)
            payloads[relative] = payload
            entries.append({
                "path": relative,
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
                "mode": mode,
            })

        for prefix in normalized_allowed:
            start = root / prefix
            if start.is_symlink() or not start.exists():
                raise WorkspaceRequestBuilderError("An owner-approved workspace path is missing or symlinked.")
            try:
                resolved_start = start.resolve(strict=True)
                resolved_start.relative_to(root)
            except (OSError, ValueError) as exc:
                raise WorkspaceRequestBuilderError("Owner-approved path escapes the canonical workspace root.") from exc
            if resolved_start != start:
                raise WorkspaceRequestBuilderError("Owner-approved path contains a symlinked parent component.")
            if start.is_file():
                add_file(start)
                continue
            if not start.is_dir():
                raise WorkspaceRequestBuilderError("Owner-approved workspace path is not a file or directory.")
            for current, directories, files in os.walk(start, topdown=True, followlinks=False):
                visited_directories += 1
                if visited_directories > _MAX_SNAPSHOT_DIRECTORIES:
                    raise WorkspaceRequestBuilderError("Approved workspace exceeds the directory-traversal safety limit.")
                current_path = Path(current)
                retained = []
                for name in directories:
                    child = current_path / name
                    if child.is_symlink():
                        raise WorkspaceRequestBuilderError("Approved workspace contains a symlinked directory.")
                    if name in _IGNORED_DIRS:
                        continue
                    retained.append(name)
                directories[:] = retained
                for name in files:
                    child = current_path / name
                    if child.is_symlink():
                        raise WorkspaceRequestBuilderError("Approved workspace contains a symlinked file.")
                    add_file(child)

        if not entries:
            raise WorkspaceRequestBuilderError("Owner-approved workspace snapshot contains no files.")
        entries.sort(key=lambda item: item["path"])
        return {"files": entries}, payloads

    def __call__(
        self,
        *,
        target: str,
        mission: dict[str, Any],
        checks: list[str],
        profiles: list[str],
        base_revision: str,
    ) -> AttemptRequest:
        profile_to_check = {"python-tests": "python_tests", "python-compile": "python_compile", "worker-specialists": "worker_specialist_tests"}
        if (len(checks) != 1 or len(profiles) != 1
                or profile_to_check.get(profiles[0]) != checks[0]):
            raise WorkspaceRequestBuilderError("Requested check does not map to one qualified fixed guest profile.")
        approval = mission.get("execution_approval") if isinstance(mission, dict) else None
        if not isinstance(approval, dict):
            raise WorkspaceRequestBuilderError("A direct owner-signed execution approval is required.")
        tasks = mission.get("tasks") if isinstance(mission, dict) else None
        if not isinstance(tasks, list) or approval.get("task_id") not in {
            task.get("id") for task in tasks if isinstance(task, dict)
        }:
            raise WorkspaceRequestBuilderError("Owner approval task is not part of the supplied mission.")
        limits = approval.get("resource_limits")
        allowed_paths = approval.get("allowed_paths")
        if (not isinstance(limits, dict) or set(limits) != _RESOURCE_LIMIT_KEYS
                or not isinstance(allowed_paths, list) or not allowed_paths):
            raise WorkspaceRequestBuilderError("Owner approval resource or path scope is incomplete.")
        if approval.get("command_profile") not in self.allowed_command_profiles:
            raise WorkspaceRequestBuilderError("Owner approval requests an unsupported command profile.")
        scope_digest = approval_scope_digest(approval)
        # Verify the detached owner signature before reading workspace bytes.
        # The signed workspace digest is compared to the exact snapshot below.
        try:
            verified_approval = verify_owner_approval(
                approval,
                expected_owner_id=self.expected_owner_id,
                expected_mission_id=mission["id"],
                expected_signing_key_id=self.expected_signing_key_id,
                expected_attempt_id=approval["attempt_id"],
                expected_task_id=approval["task_id"],
                expected_workspace_digest=approval["workspace_digest"],
                expected_fencing_token=approval["fencing_token"],
                allowed_command_profiles=self.allowed_command_profiles,
                now_ms=self.now_ms(),
                signature_verifier=self.signature_verifier,
            )
        except Exception as exc:
            raise WorkspaceRequestBuilderError("Owner approval signature or scope verification failed.") from exc
        allowed_paths = verified_approval["allowed_paths"]
        limits = verified_approval["resource_limits"]
        snapshot, payloads = self._snapshot(
            target, allowed_paths, limits["disk_bytes"]
        )
        manifest: dict[str, Any] = {
            "schema_version": 1,
            "attempt_id": approval["attempt_id"],
            "task_id": approval["task_id"],
            "approval_scope_digest": scope_digest,
            "fencing_token": approval["fencing_token"],
            "files": snapshot["files"],
        }
        manifest["workspace_digest"] = workspace_manifest_digest(manifest)
        if manifest["workspace_digest"] != approval.get("workspace_digest"):
            raise WorkspaceRequestBuilderError("Owner signature is not bound to the current exact workspace snapshot.")
        try:
            validate_workspace_manifest(
                manifest,
                expected_attempt_id=approval["attempt_id"],
                expected_task_id=approval["task_id"],
                expected_approval_scope_digest=scope_digest,
                expected_fencing_token=approval["fencing_token"],
                allowed_paths=allowed_paths,
                max_total_bytes=limits["disk_bytes"],
            )
            if manifest["workspace_digest"] != verified_approval["workspace_digest"]:
                raise WorkspaceRequestBuilderError("Signed approval does not match the snapshotted workspace.")
            self.ledger.register_verified_approval(
                attempt_id=verified_approval["attempt_id"],
                task_id=verified_approval["task_id"],
                approval_scope_digest=verified_approval["approval_scope_digest"],
                fencing_token=verified_approval["fencing_token"],
                workspace_digest=verified_approval["workspace_digest"],
            )
        except Exception as exc:
            raise WorkspaceRequestBuilderError("Owner approval or workspace manifest verification failed.") from exc
        return AttemptRequest(
            attempt_id=approval["attempt_id"],
            task_id=approval["task_id"],
            approval_scope_digest=scope_digest,
            fencing_token=approval["fencing_token"],
            workspace_digest=manifest["workspace_digest"],
            manifest=manifest,
            allowed_paths=list(allowed_paths),
            payloads=payloads,
            command_profile=approval["command_profile"],
            limits=dict(limits),
        )
