#!/usr/bin/env python3
"""Durable, dependency-aware mission ledger for JARVIS autonomous engineering.

The ledger stores plans and evidence only. It never executes commands, edits source,
publishes branches, or changes approval policy.
"""
from __future__ import annotations

import fcntl
import json
import os
import re
import tempfile
import time
from pathlib import Path

MISSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
TASK_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
STATUSES = {"pending", "running", "blocked", "completed", "failed", "cancelled"}
TRANSITIONS = {
    "pending": {"running", "blocked", "cancelled"},
    "running": {"running", "pending", "blocked", "completed", "failed", "cancelled"},
    "blocked": {"pending", "cancelled"},
    "failed": {"pending", "cancelled"},
    "completed": set(),
    "cancelled": set(),
}


class LedgerError(ValueError):
    """Invalid or unsafe mission-ledger operation."""


def store_root() -> Path:
    configured = os.environ.get("JARVIS_MISSION_STORE")
    return Path(configured).expanduser() if configured else Path.home() / ".jarvis" / "missions"


def _mission_path(mission_id: str, root: Path | None = None) -> Path:
    if not isinstance(mission_id, str) or not MISSION_ID.fullmatch(mission_id):
        raise LedgerError("Invalid mission ID.")
    base = (root or store_root()).expanduser()
    if base.exists() and base.is_symlink():
        raise LedgerError("Mission store cannot be a symbolic link.")
    return base / (mission_id + ".json")


def _validate_plan(mission_id: str, goal: str, tasks: list[dict]) -> list[dict]:
    if not isinstance(goal, str) or not goal.strip() or len(goal) > 2000:
        raise LedgerError("Mission goal must contain 1-2000 characters.")
    if not isinstance(tasks, list) or not 1 <= len(tasks) <= 100:
        raise LedgerError("A mission must contain between 1 and 100 tasks.")
    normalized, seen = [], set()
    for item in tasks:
        if not isinstance(item, dict):
            raise LedgerError("Each task must be an object.")
        task_id, title = item.get("id"), item.get("title")
        if not isinstance(task_id, str) or not TASK_ID.fullmatch(task_id) or task_id in seen:
            raise LedgerError("Task IDs must be unique valid identifiers.")
        if not isinstance(title, str) or not title.strip() or len(title) > 300:
            raise LedgerError("Each task needs a title of at most 300 characters.")
        deps = item.get("depends_on", [])
        if not isinstance(deps, list) or any(not isinstance(dep, str) for dep in deps):
            raise LedgerError("Task dependencies must be a list of task IDs.")
        seen.add(task_id)
        normalized.append({
            "id": task_id, "title": title.strip(), "depends_on": list(dict.fromkeys(deps)),
            "status": "pending", "attempts": 0, "checkpoint": None,
            "evidence": [], "updated_at_ms": None,
        })
    for task in normalized:
        if task["id"] in task["depends_on"] or any(dep not in seen for dep in task["depends_on"]):
            raise LedgerError("Task dependencies must reference other tasks and cannot be self-referential.")
    _assert_acyclic(normalized)
    return normalized


def _assert_acyclic(tasks: list[dict]) -> None:
    graph = {task["id"]: task["depends_on"] for task in tasks}
    visiting, visited = set(), set()

    def visit(node: str) -> None:
        if node in visiting:
            raise LedgerError("Task dependency graph contains a cycle.")
        if node in visited:
            return
        visiting.add(node)
        for dependency in graph[node]:
            visit(dependency)
        visiting.remove(node)
        visited.add(node)

    for node in graph:
        visit(node)


def _read(path: Path) -> dict:
    if path.is_symlink() or not path.is_file():
        raise LedgerError("Mission ledger entry is missing or unsafe.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LedgerError("Mission ledger entry is unreadable.") from exc
    if not isinstance(data, dict) or not isinstance(data.get("tasks"), list):
        raise LedgerError("Mission ledger entry has an invalid structure.")
    return data


def _write_atomic(path: Path, data: dict) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise LedgerError("Refusing to write through a symbolic link.")
    os.chmod(path.parent, 0o700)
    fd, temporary_name = tempfile.mkstemp(prefix=".mission-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)


def _validate_authorization(authorization: dict | None) -> dict | None:
    if authorization is None:
        return None
    if not isinstance(authorization, dict):
        raise LedgerError("Mission authorization must be an object.")
    allowed_paths = authorization.get("allowed_paths")
    max_changed_files = authorization.get("max_changed_files")
    max_build_minutes = authorization.get("max_build_minutes")
    if (not isinstance(allowed_paths, list) or not allowed_paths
            or not all(isinstance(path, str) and path and not path.startswith("/")
                       and ".." not in Path(path).parts for path in allowed_paths)):
        raise LedgerError("Approved mission authorization needs repository-relative allowed paths.")
    if not isinstance(max_changed_files, int) or not 1 <= max_changed_files <= 500:
        raise LedgerError("Approved mission file budget is invalid.")
    if not isinstance(max_build_minutes, int) or not 1 <= max_build_minutes <= 240:
        raise LedgerError("Approved mission build budget is invalid.")
    return {
        "allowed_paths": list(dict.fromkeys(allowed_paths)),
        "max_changed_files": max_changed_files,
        "max_build_minutes": max_build_minutes,
    }


def create_mission(mission_id: str, goal: str, tasks: list[dict], *,
                   approved_by_user: bool, root: Path | None = None,
                   authorization: dict | None = None) -> dict:
    if approved_by_user is not True:
        raise LedgerError("Creating an executable mission requires explicit user approval.")
    path = _mission_path(mission_id, root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink():
        raise LedgerError("Mission store cannot be a symbolic link.")
    os.chmod(path.parent, 0o700)
    lock_path = path.with_suffix(".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(lock_fd, "a+") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        if path.exists():
            raise LedgerError("Mission already exists; refusing to overwrite its history.")
        now = int(time.time() * 1000)
        data = {
            "schema_version": 1, "mission_id": mission_id, "goal": goal.strip(),
            "status": "active", "revision": 1, "created_at_ms": now,
            "updated_at_ms": now, "approved_by_user": True,
            "authorization": _validate_authorization(authorization),
            "tasks": _validate_plan(mission_id, goal, tasks),
            "history": [{"revision": 1, "event": "created", "at_ms": now}],
        }
        _write_atomic(path, data)
        return data


def load_mission(mission_id: str, root: Path | None = None) -> dict:
    return _read(_mission_path(mission_id, root))


def attach_execution_approval(
    mission_id: str,
    approval: dict,
    *,
    expected_revision: int,
    root: Path | None = None,
) -> dict:
    """Persist one owner-signed per-attempt grant for the host verifier.

    This local ledger performs structural and expiry checks only. The trusted
    Firecracker request builder must still verify the detached owner signature
    against its pinned public key before registering the grant in AttemptLedger.
    """
    required = {
        "schema_version", "owner_id", "mission_id", "attempt_id", "task_id", "workspace_digest",
        "fencing_token", "command_profile", "allowed_paths", "resource_limits",
        "network_policy", "issued_at_ms", "expires_at_ms", "signing_key_id", "signature",
    }
    if not isinstance(approval, dict) or set(approval) != required:
        raise LedgerError("Execution approval has missing or unsupported fields.")
    if approval.get("schema_version") != 1 or approval.get("network_policy") != "deny_all":
        raise LedgerError("Execution approval schema or network policy is invalid.")
    for key in ("owner_id", "mission_id", "attempt_id", "task_id", "command_profile", "signing_key_id", "signature"):
        if not isinstance(approval.get(key), str) or not approval[key] or len(approval[key]) > 256:
            raise LedgerError("Execution approval identity fields are invalid.")
    if (not isinstance(approval.get("workspace_digest"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", approval["workspace_digest"])
            or not isinstance(approval.get("fencing_token"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", approval["fencing_token"])):
        raise LedgerError("Execution approval workspace or fencing digest is invalid.")
    if (not isinstance(approval.get("allowed_paths"), list) or not approval["allowed_paths"]
            or len(approval["allowed_paths"]) > 64
            or not isinstance(approval.get("resource_limits"), dict)):
        raise LedgerError("Execution approval path or resource scope is invalid.")
    issued = approval.get("issued_at_ms")
    expires = approval.get("expires_at_ms")
    now = int(time.time() * 1000)
    if (isinstance(issued, bool) or not isinstance(issued, int)
            or isinstance(expires, bool) or not isinstance(expires, int)
            or issued > now or expires <= now or expires <= issued
            or expires - issued > 5 * 60 * 1000):
        raise LedgerError("Execution approval is expired, not yet valid, or exceeds the five-minute lifetime.")
    path = _mission_path(mission_id, root)
    lock_path = path.with_suffix(".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(lock_fd, "a+") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        mission = _read(path)
        if mission.get("revision") != expected_revision:
            raise LedgerError("Mission revision conflict; reload before attaching execution approval.")
        if mission.get("status") != "active":
            raise LedgerError("Execution approval can only be attached to an active mission.")
        if approval.get("mission_id") != mission_id:
            raise LedgerError("Execution approval is bound to a different mission.")
        task = next(
            (item for item in mission.get("tasks", [])
             if isinstance(item, dict) and item.get("id") == approval["task_id"]),
            None,
        )
        if task is None or task.get("status") in {"completed", "cancelled"}:
            raise LedgerError("Execution approval must target an unfinished task in this mission.")
        authorization = mission.get("authorization")
        authorized_paths = authorization.get("allowed_paths") if isinstance(authorization, dict) else None
        if not isinstance(authorized_paths, list) or not authorized_paths:
            raise LedgerError("Mission has no persisted path authorization for execution.")
        for approved_path in approval["allowed_paths"]:
            if (not isinstance(approved_path, str) or not approved_path
                    or approved_path.startswith("/") or "\\" in approved_path
                    or any(part in ("", ".", "..") for part in approved_path.split("/"))):
                raise LedgerError("Execution approval contains an unsafe path scope.")
            if not any(
                isinstance(scope, str) and (
                    approved_path == scope or approved_path.startswith(scope.rstrip("/") + "/")
                )
                for scope in authorized_paths
            ):
                raise LedgerError("Execution approval cannot widen the mission's persisted path authorization.")
        previous = mission.get("execution_approval")
        if isinstance(previous, dict) and previous.get("expires_at_ms", 0) > now:
            raise LedgerError("An unexpired execution approval is already attached to this mission.")
        mission["execution_approval"] = dict(approval)
        mission["revision"] += 1
        mission["updated_at_ms"] = now
        mission.setdefault("history", []).append({
            "revision": mission["revision"],
            "event": "execution_approval_attached",
            "attempt_id": approval["attempt_id"],
            "at_ms": now,
        })
        _write_atomic(path, mission)
        return mission


def next_ready_task(mission: dict) -> dict | None:
    completed = {task["id"] for task in mission["tasks"] if task["status"] == "completed"}
    for task in mission["tasks"]:
        if task["status"] == "pending" and set(task["depends_on"]).issubset(completed):
            return dict(task)
    return None


def transition_task(mission_id: str, task_id: str, new_status: str, *,
                    expected_revision: int, checkpoint: dict | None = None,
                    evidence: dict | None = None, root: Path | None = None) -> dict:
    if new_status not in STATUSES:
        raise LedgerError("Unknown task status.")
    path = _mission_path(mission_id, root)
    lock_path = path.with_suffix(".lock")
    lock_fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(lock_fd, "a+") as lock:
        os.fchmod(lock.fileno(), 0o600)
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        mission = _read(path)
        if mission.get("revision") != expected_revision:
            raise LedgerError("Mission revision conflict; reload before updating.")
        task = next((item for item in mission["tasks"] if item["id"] == task_id), None)
        if task is None:
            raise LedgerError("Task does not exist.")
        if new_status not in TRANSITIONS[task["status"]]:
            raise LedgerError("Invalid task status transition.")
        completed = {item["id"] for item in mission["tasks"] if item["status"] == "completed"}
        if new_status == "running" and not set(task["depends_on"]).issubset(completed):
            raise LedgerError("Task cannot start until all dependencies are completed.")
        if checkpoint is not None and not isinstance(checkpoint, dict):
            raise LedgerError("Checkpoint must be a JSON object.")
        if evidence is not None and not isinstance(evidence, dict):
            raise LedgerError("Evidence must be a JSON object.")
        now = int(time.time() * 1000)
        previous_status = task["status"]
        task["status"] = new_status
        task["updated_at_ms"] = now
        if new_status == "running" and previous_status != "running":
            task["attempts"] += 1
        if checkpoint is not None:
            task["checkpoint"] = checkpoint
        if evidence is not None:
            task["evidence"].append(evidence)
        mission["revision"] += 1
        mission["updated_at_ms"] = now
        mission["status"] = (
            "completed" if all(item["status"] == "completed" for item in mission["tasks"])
            else "cancelled" if all(item["status"] in {"completed", "cancelled"} for item in mission["tasks"])
            else "active"
        )
        event = "task_checkpoint" if new_status == previous_status == "running" else "task_" + new_status
        mission["history"].append({
            "revision": mission["revision"], "event": event,
            "task_id": task_id, "at_ms": now,
        })
        _write_atomic(path, mission)
        return mission
