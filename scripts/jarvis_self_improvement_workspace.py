#!/usr/bin/env python3
"""Isolated, approval-gated workspace for JARVIS self-improvement missions.

This adapter never merges, pushes, deploys, or edits the primary checkout.
Requests are JSON objects supplied by the authenticated Termux task bridge.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = Path(tempfile.gettempdir()) / "jarvis-self-improvement-workspaces"
MISSION_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
PROTECTED = re.compile(
    r"(^|/)(\.git|\.env([^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|"
    r"secrets?([^/]*)?|credentials?([^/]*)?|local\.properties|gradle\.properties|"
    r"google-services\.json|id_rsa|id_ed25519|authorized_keys)(/|$)|"
    r"\.(pem|key|p12|pfx|keystore|jks|mobileprovision)$",
    re.IGNORECASE,
)
CHECKS = {
    "worker_tests": [["npm", "test"], ["npm", "run", "typecheck"]],
    "android_unit": [["./gradlew", "testDebugUnitTest", "--no-daemon"]],
    "android_build": [["./gradlew", "assembleDebug", "--no-daemon"]],
}


class WorkspaceError(RuntimeError):
    pass


def run(args: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        output = exc.stdout or ""
        if isinstance(output, bytes):
            output = output.decode("utf-8", errors="replace")
        raise WorkspaceError(f"Command timed out after {timeout}s: {args[0]}\n{output[-3000:]}") from exc


def git(cwd: Path, *args: str, timeout: int = 120) -> str:
    result = run(["git", *args], cwd, timeout)
    if result.returncode:
        raise WorkspaceError(f"git {' '.join(args)} failed ({result.returncode}): {result.stdout[-3000:]}")
    return result.stdout.strip()


def validate_mission(request: dict) -> dict:
    mission = request.get("mission")
    if not isinstance(mission, dict) or mission.get("approved_by_user") is not True:
        raise WorkspaceError("An explicitly user-approved mission envelope is required.")
    mission_id = mission.get("id")
    if not isinstance(mission_id, str) or not MISSION_ID.fullmatch(mission_id):
        raise WorkspaceError("Invalid mission ID.")
    now_ms = int(time.time() * 1000)
    if not isinstance(mission.get("expires_at_ms"), int) or mission["expires_at_ms"] <= now_ms:
        raise WorkspaceError("Mission approval is expired or has no valid expiry.")
    if (not isinstance(mission.get("created_at_ms"), int)
            or mission["created_at_ms"] > now_ms
            or mission["expires_at_ms"] <= mission["created_at_ms"]):
        raise WorkspaceError("Mission creation or expiry timestamp is invalid.")
    max_files = mission.get("max_changed_files", 1)
    max_minutes = mission.get("max_build_minutes", 10)
    if not isinstance(max_files, int) or not 1 <= max_files <= 500:
        raise WorkspaceError("Changed-file budget must be between 1 and 500.")
    if not isinstance(max_minutes, int) or not 1 <= max_minutes <= 240:
        raise WorkspaceError("Build-time budget must be between 1 and 240 minutes.")
    allowed = mission.get("allowed_paths")
    if not isinstance(allowed, list) or not allowed or not all(
        isinstance(p, str) and p and not p.startswith("/") and ".." not in Path(p).parts
        for p in allowed
    ):
        raise WorkspaceError("Mission must declare one or more repository-relative allowed_paths.")
    return mission


def workspace_for(mission: dict) -> Path:
    return WORKSPACES / mission["id"]


def ensure_worktree(mission: dict, base_revision: str) -> tuple[Path, str]:
    if not re.fullmatch(r"[0-9a-f]{40}", base_revision):
        raise WorkspaceError("A full base commit SHA is required.")
    if not ROOT.is_dir() or not (ROOT / ".git").exists():
        raise WorkspaceError("Primary repository checkout is unavailable.")
    if git(ROOT, "status", "--porcelain"):
        raise WorkspaceError("Primary checkout must be clean before creating an isolated workspace.")
    actual = git(ROOT, "rev-parse", base_revision)
    if actual != base_revision:
        raise WorkspaceError("Base revision could not be verified.")
    target = workspace_for(mission)
    if target.exists():
        raise WorkspaceError("A workspace already exists for this mission; refusing to reuse it.")
    target.parent.mkdir(parents=True, exist_ok=True)
    branch = "jarvis/self-improve/" + mission["id"]
    result = run(["git", "worktree", "add", "-b", branch, str(target), base_revision], ROOT, 180)
    if result.returncode:
        raise WorkspaceError("Could not create isolated worktree: " + result.stdout[-3000:])
    return target, branch


def allowed_path(path: str, prefixes: list[str]) -> bool:
    normalized = Path(path).as_posix()
    if normalized.startswith("/") or ".." in Path(normalized).parts or PROTECTED.search(normalized):
        return False
    return any(normalized == prefix or normalized.startswith(prefix.rstrip("/") + "/")
               for prefix in prefixes)


def inspect(request: dict, mission: dict) -> dict:
    base = request.get("base_revision")
    if not isinstance(base, str):
        raise WorkspaceError("base_revision is required.")
    target, branch = ensure_worktree(mission, base)
    changed = git(target, "status", "--porcelain")
    head = git(target, "rev-parse", "HEAD")
    return {"ok": True, "operation": "inspect", "mission_id": mission["id"],
            "workspace": str(target), "branch": branch, "base_revision": base,
            "revision": head, "working_tree_clean": not bool(changed),
            "evidence": "Created a new Git worktree and branch from the verified base commit."}


def apply_patch(request: dict, mission: dict) -> dict:
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Mission workspace does not exist; inspect must run first.")
    patch = request.get("patch")
    if not isinstance(patch, str) or not patch.strip() or len(patch.encode()) > 6_000:
        raise WorkspaceError("A non-empty patch up to 6 KiB is required by the authenticated device-queue payload limit.")
    # Parse the patch before applying it; the temporary file is outside the checkout.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".patch", delete=False) as handle:
        handle.write(patch)
        patch_path = Path(handle.name)
    try:
        parsed = run(["git", "apply", "--numstat", str(patch_path)], target, 30)
        if parsed.returncode:
            raise WorkspaceError("Patch is invalid: " + parsed.stdout[-2000:])
        paths = []
        for line in parsed.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                paths.append(parts[2])
        if not paths or len(set(paths)) > mission["max_changed_files"]:
            raise WorkspaceError("Patch is empty or exceeds the mission changed-file budget.")
        if any(not allowed_path(path, mission["allowed_paths"]) for path in paths):
            raise WorkspaceError("Patch touches a path outside the approved mission scope.")
        root = target.resolve()
        for path in paths:
            candidate = target / path
            if candidate.is_symlink():
                raise WorkspaceError("Patch cannot replace or follow a symbolic link.")
            resolved_parent = candidate.parent.resolve()
            if root not in (resolved_parent, *resolved_parent.parents):
                raise WorkspaceError("Patch path resolves outside the isolated worktree.")
        dry_run = run(["git", "apply", "--check", str(patch_path)], target, 30)
        if dry_run.returncode:
            raise WorkspaceError("Patch does not apply cleanly: " + dry_run.stdout[-2000:])
        applied = run(["git", "apply", "--whitespace=error", str(patch_path)], target, 30)
        if applied.returncode:
            raise WorkspaceError("Patch application failed: " + applied.stdout[-2000:])
    finally:
        patch_path.unlink(missing_ok=True)
    changed = git(target, "diff", "--name-only").splitlines()
    if len(changed) > mission["max_changed_files"] or any(
        not allowed_path(path, mission["allowed_paths"]) for path in changed
    ):
        git(target, "reset", "--hard", "HEAD")
        raise WorkspaceError("Post-apply scope or file budget check failed; workspace changes were reverted.")
    return {"ok": True, "operation": "apply", "mission_id": mission["id"],
            "changed_files": len(changed), "paths": changed,
            "revision": git(target, "rev-parse", "HEAD"),
            "evidence": "Patch was parsed, scope-checked, dry-run checked, and applied in the isolated worktree."}


def validate(request: dict, mission: dict) -> dict:
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Mission workspace does not exist.")
    checks = request.get("checks")
    if not isinstance(checks, list) or not checks or any(c not in CHECKS for c in checks):
        raise WorkspaceError("Validation checks must use the fixed allowlist: " + ", ".join(CHECKS))
    deadline = time.monotonic() + mission["max_build_minutes"] * 60
    results = []
    for check_name in checks:
        for command in CHECKS[check_name]:
            remaining = int(deadline - time.monotonic())
            if remaining <= 0:
                raise WorkspaceError("Mission build-time budget exhausted.")
            result = run(command, target, min(remaining, 900))
            results.append({"check": check_name, "command": " ".join(command),
                            "exit_code": result.returncode, "output": result.stdout[-6000:]})
            if result.returncode:
                return {"ok": False, "operation": "validate", "mission_id": mission["id"],
                        "results": results, "evidence": "Validation failed; no success state was reported."}
    return {"ok": True, "operation": "validate", "mission_id": mission["id"],
            "revision": git(target, "rev-parse", "HEAD"), "results": results,
            "evidence": "Every requested allowlisted validation command exited successfully."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inspect", "apply", "validate"))
    parser.add_argument("--request", required=True, help="JSON request from the authenticated device task bridge")
    args = parser.parse_args()
    try:
        request = json.loads(args.request)
        if not isinstance(request, dict):
            raise WorkspaceError("Request must be a JSON object.")
        mission = validate_mission(request)
        result = {"inspect": inspect, "apply": apply_patch, "validate": validate}[args.operation](request, mission)
        print(json.dumps(result, separators=(",", ":")))
        return 0 if result.get("ok") else 2
    except (WorkspaceError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "operation": args.operation, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
