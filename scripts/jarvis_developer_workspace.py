#!/usr/bin/env python3
"""Permission-bounded project workspace for JARVIS Developer Studio.

This module deliberately exposes file operations and fixed validation presets,
not an arbitrary shell or unrestricted host filesystem. The caller must first
validate an authenticated, explicitly approved mission envelope.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path, PurePosixPath

WORKSPACE_ROOT = Path(os.environ.get(
    "JARVIS_DEVELOPER_WORKSPACES",
    str(Path.home() / ".jarvis" / "developer-workspaces"),
)).expanduser()
MISSION_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
PROTECTED = re.compile(
    r"(^|/)(\.git|\.env([^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|"
    r"secrets?([^/]*)?|credentials?([^/]*)?|local\.properties|gradle\.properties|"
    r"google-services\.json|id_rsa|id_ed25519|authorized_keys)(/|$)|"
    r"\.(pem|key|p12|pfx|keystore|jks|mobileprovision)$",
    re.IGNORECASE,
)
MAX_FILES = 100
MAX_FILE_BYTES = 256_000
MAX_TOTAL_BYTES = 1_000_000
MAX_INSPECT_FILES = 300
MAX_COMMAND_SECONDS = 180

CHECKS = {
    "node_test": ["npm", "test"],
    "node_build": ["npm", "run", "build"],
    "node_typecheck": ["npm", "run", "typecheck"],
    "python_unittest": ["python", "-m", "unittest", "discover", "-v"],
    "python_pytest": ["python", "-m", "pytest", "-q"],
    "android_unit": ["./gradlew", "testDebugUnitTest", "--no-daemon"],
    "android_build": ["./gradlew", "assembleDebug", "--no-daemon"],
}


class DeveloperWorkspaceError(RuntimeError):
    pass


def _mission_id(value: object) -> str:
    if not isinstance(value, str) or not MISSION_ID.fullmatch(value):
        raise DeveloperWorkspaceError("A valid approved mission ID is required.")
    return value


def _root() -> Path:
    root = WORKSPACE_ROOT.resolve()
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        root.chmod(0o700)
    except OSError:
        pass
    return root


def _workspace(mission_id: object, create: bool = False) -> Path:
    mission = _mission_id(mission_id)
    root = _root()
    candidate = root / mission
    if candidate.is_symlink():
        raise DeveloperWorkspaceError("Workspace symlinks are not permitted.")
    if create:
        candidate.mkdir(mode=0o700, parents=False, exist_ok=True)
    if not candidate.exists() or not candidate.is_dir():
        raise DeveloperWorkspaceError("Developer workspace does not exist; create it first.")
    resolved = candidate.resolve()
    if resolved.parent != root:
        raise DeveloperWorkspaceError("Workspace escaped its configured root.")
    try:
        resolved.chmod(0o700)
    except OSError:
        pass
    return resolved


def _safe_relative(value: object) -> str:
    if not isinstance(value, str) or not value or len(value) > 240:
        raise DeveloperWorkspaceError("File path must be a non-empty relative path under 240 characters.")
    if "\\" in value or value.startswith("/") or re.match(r"^[A-Za-z]:", value):
        raise DeveloperWorkspaceError("Absolute paths and backslash paths are not permitted.")
    if any(part in ("", ".", "..") for part in value.split("/")):
        raise DeveloperWorkspaceError("Path traversal and ambiguous path segments are not permitted.")
    path = PurePosixPath(value)
    if any(part in ("", ".", "..") for part in path.parts):
        raise DeveloperWorkspaceError("Path traversal and ambiguous path segments are not permitted.")
    normalized = path.as_posix()
    if PROTECTED.search(normalized) or normalized.startswith(".git/"):
        raise DeveloperWorkspaceError("Protected credential or repository metadata paths cannot be edited.")
    return normalized


def _target(workspace: Path, relative: str, allow_missing: bool = True) -> Path:
    target = workspace.joinpath(*PurePosixPath(relative).parts)
    current = workspace
    for part in PurePosixPath(relative).parts:
        current = current / part
        if current.is_symlink():
            raise DeveloperWorkspaceError("Symlink traversal is not permitted.")
    resolved_parent = target.parent.resolve()
    if resolved_parent != workspace and workspace not in resolved_parent.parents:
        raise DeveloperWorkspaceError("File path escaped the mission workspace.")
    if target.exists() and not target.is_file():
        raise DeveloperWorkspaceError("Only regular files may be accessed.")
    if not allow_missing and not target.is_file():
        raise DeveloperWorkspaceError("Requested project file does not exist.")
    return target


def create_workspace(mission_id: object) -> dict:
    workspace = _workspace(mission_id, create=True)
    return {"ok": True, "mission_id": str(mission_id), "workspace": str(workspace),
            "status": "created_or_resumed", "isolated": True}


def inspect_workspace(mission_id: object) -> dict:
    workspace = _workspace(mission_id)
    files = []
    total_bytes = 0
    for path in sorted(workspace.rglob("*")):
        relative = path.relative_to(workspace).as_posix()
        if path.is_symlink():
            raise DeveloperWorkspaceError("Workspace contains a symlink; inspection stopped safely.")
        if path.is_dir():
            continue
        if PROTECTED.search(relative) or relative.startswith(".git/"):
            continue
        if not path.is_file():
            continue
        size = path.stat().st_size
        total_bytes += size
        files.append({"path": relative, "bytes": size})
        if len(files) >= MAX_INSPECT_FILES:
            break
    return {"ok": True, "mission_id": str(mission_id), "file_count": len(files),
            "total_bytes": total_bytes, "files": files}


def write_files(mission_id: object, files: object) -> dict:
    workspace = _workspace(mission_id)
    if not isinstance(files, dict) or not files or len(files) > MAX_FILES:
        raise DeveloperWorkspaceError("Provide between 1 and 100 project files.")
    prepared = []
    total = 0
    for raw_path, content in files.items():
        relative = _safe_relative(raw_path)
        if not isinstance(content, str):
            raise DeveloperWorkspaceError("Every project file must contain UTF-8 text.")
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_FILE_BYTES:
            raise DeveloperWorkspaceError("A project file exceeds the 256 KB limit.")
        total += len(encoded)
        prepared.append((relative, encoded))
    if total > MAX_TOTAL_BYTES:
        raise DeveloperWorkspaceError("The project write exceeds the 1 MB mission limit.")
    # Validate every path before changing any file, then stage and atomically replace.
    targets = [(relative, _target(workspace, relative)) for relative, _ in prepared]
    written = []
    for (relative, encoded), (_, target) in zip(prepared, targets):
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.parent.resolve() != workspace and workspace not in target.parent.resolve().parents:
            raise DeveloperWorkspaceError("Project directory escaped the mission workspace.")
        fd, temporary_name = tempfile.mkstemp(prefix=".jarvis-write-", dir=str(target.parent))
        temporary = Path(temporary_name)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        written.append({"path": relative, "bytes": len(encoded)})
    return {"ok": True, "mission_id": str(mission_id), "written": written,
            "total_bytes": total, "workspace_only": True}


def _safe_environment() -> dict[str, str]:
    allowed = (
        "PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "TERM",
        "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_USER_HOME",
        "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT", "GRADLE_USER_HOME",
    )
    env = {key: os.environ[key] for key in allowed if os.environ.get(key)}
    env.update({"GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "Never"})
    return env


def validate_workspace(mission_id: object, checks: object) -> dict:
    workspace = _workspace(mission_id)
    if not isinstance(checks, list) or not checks or len(checks) > 4:
        raise DeveloperWorkspaceError("Select between 1 and 4 fixed validation checks.")
    if any(not isinstance(check, str) or check not in CHECKS for check in checks):
        raise DeveloperWorkspaceError("Validation contains a command outside the fixed allowlist.")
    results = []
    for check in checks:
        command = CHECKS[check]
        if check.startswith("node_") and not (workspace / "package.json").is_file():
            results.append({"check": check, "ok": False, "skipped": True,
                            "error": "package.json is missing."})
            continue
        if check.startswith("python_") and not any((workspace / name).exists() for name in ("pyproject.toml", "setup.cfg", "tests")):
            results.append({"check": check, "ok": False, "skipped": True,
                            "error": "No Python project or tests directory was found."})
            continue
        if check.startswith("android_") and not (workspace / "gradlew").is_file():
            results.append({"check": check, "ok": False, "skipped": True,
                            "error": "Gradle wrapper is missing."})
            continue
        try:
            completed = subprocess.run(
                command, cwd=workspace, env=_safe_environment(), text=True,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=MAX_COMMAND_SECONDS, check=False, shell=False,
            )
            output = completed.stdout[-6000:]
            results.append({"check": check, "ok": completed.returncode == 0,
                            "exit_code": completed.returncode, "output": output})
        except subprocess.TimeoutExpired as exc:
            output = exc.stdout or ""
            if isinstance(output, bytes):
                output = output.decode("utf-8", errors="replace")
            results.append({"check": check, "ok": False, "timed_out": True,
                            "output": output[-6000:]})
    return {"ok": bool(results) and all(item["ok"] for item in results),
            "mission_id": str(mission_id), "results": results,
            "note": "Only fixed commands ran. Dependencies were not installed and no deployment occurred."}


def execute(operation: str, request: dict) -> dict:
    if not isinstance(request, dict):
        raise DeveloperWorkspaceError("Request must be an object.")
    mission_id = _mission_id(request.get("mission_id"))
    if operation == "developer_create":
        return create_workspace(mission_id)
    if operation == "developer_inspect":
        return inspect_workspace(mission_id)
    if operation == "developer_write":
        return write_files(mission_id, request.get("files"))
    if operation == "developer_validate":
        return validate_workspace(mission_id, request.get("checks"))
    raise DeveloperWorkspaceError("Unsupported Developer Studio operation.")


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("developer_create", "developer_inspect", "developer_write", "developer_validate"))
    parser.add_argument("--request", required=True)
    args = parser.parse_args()
    try:
        result = execute(args.operation, json.loads(args.request))
        print(json.dumps(result, separators=(",", ":")))
        raise SystemExit(0 if result.get("ok") else 2)
    except (DeveloperWorkspaceError, ValueError, OSError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)[:500]}, separators=(",", ":")))
        raise SystemExit(2)
