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
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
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
    # The isolated worktree root is the Android repository; the Node project lives in worker/.
    "worker_tests": [["npm", "--prefix", "worker", "test"],
                     ["npm", "--prefix", "worker", "run", "typecheck"]],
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
    branch = "jarvis/self-improve/" + mission["id"]
    if target.exists() or target.is_symlink():
        # A restarted agent must recover the same isolated worktree, never create
        # a second branch or discard edits left by an interrupted mission.
        if target.is_symlink() or target.resolve().parent != WORKSPACES.resolve():
            raise WorkspaceError("Existing mission workspace path is unsafe.")
        if not (target / ".git").exists():
            raise WorkspaceError("Existing mission workspace is not a registered Git worktree.")
        top_level = Path(git(target, "rev-parse", "--show-toplevel")).resolve()
        if top_level != target.resolve():
            raise WorkspaceError("Existing mission workspace resolves to a different checkout.")
        if git(target, "branch", "--show-current") != branch:
            raise WorkspaceError("Existing mission workspace belongs to a different branch.")
        ancestor = run(["git", "merge-base", "--is-ancestor", base_revision, "HEAD"], target, 30)
        if ancestor.returncode:
            raise WorkspaceError("Existing mission workspace does not descend from the approved base.")
        tracked = git(target, "diff", base_revision, "--name-only").splitlines()
        untracked = git(target, "ls-files", "--others", "--exclude-standard").splitlines()
        changed = sorted(set(tracked + untracked))
        if len(changed) > mission["max_changed_files"] or any(
            not allowed_path(path, mission["allowed_paths"]) for path in changed
        ):
            raise WorkspaceError("Existing mission workspace contains changes outside its approved scope.")
        root = target.resolve()
        for relative in changed:
            candidate = target / relative
            if candidate.is_symlink() or root not in (candidate.parent.resolve(), *candidate.parent.resolve().parents):
                raise WorkspaceError("Existing mission workspace contains an unsafe symbolic-link path.")
        return target, branch
    target.parent.mkdir(parents=True, exist_ok=True)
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

def redact_model_context(value):
    value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]{20,}", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)['\"]?[^'\"\s,;]{8,}", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}", "[REDACTED_CREDENTIAL]", value)
    return value


def model_context(target, mission, extra=""):
    files = []
    for relative in git(target, "ls-files").splitlines():
        if not allowed_path(relative, mission["allowed_paths"]) or PROTECTED.search(relative):
            continue
        if any(part in (".git", ".gradle", "build", "node_modules") for part in Path(relative).parts):
            continue
        path = target / relative
        if path.is_symlink() or not path.is_file():
            continue
        try:
            if path.stat().st_size > 100000: continue
            source = redact_model_context(path.read_text(encoding="utf-8"))
            if len(source) > 2200:
                source = source[:1500] + "\n[Middle of file omitted for bounded AI context]\n" + source[-700:]
        except (OSError, UnicodeDecodeError):
            continue
        score = (
            12 if relative == "worker/src/index.ts" else
            11 if relative == "scripts/jarvis_self_improvement_workspace.py" else
            10 if relative == "scripts/jarvis_termux_agent.py" else
            9 if relative.endswith("/MainActivity.kt") else
            8 if relative.endswith("/JarvisDevicePairingClient.kt") else
            7 if relative.startswith(("worker/test/", "app/src/test/", "tests/")) else
            5 if relative.startswith(("worker/src/", "scripts/")) else
            3 if relative.startswith("app/src/main/") else 1
        )
        files.append((score, relative, source))
    files.sort(key=lambda item: (-item[0], item[1]))
    chunks, used = [], 0
    for _, name, source in files:
        part = "\n--- " + name + " ---\n" + source
        if used + len(part) <= 9300:
            chunks.append(part)
            used += len(part)
        if len(chunks) == 12: break
    tree = "\n".join(item[1] for item in files[:80])
    return ("Base: " + git(target, "rev-parse", "HEAD") + "\nApproved tracked paths:\n" + tree[:1800]
            + "\nStatus:\n" + git(target, "status", "--short")[:500] + "\n"
            + "\n".join(chunks) + "\n" + extra[:3500])[:11800]


def ask_model(prompt, context, deadline=None):
    base = os.environ.get("JARVIS_AI_GATEWAY_URL", "https://jarvis-ai-gateway.juttfaizan794.workers.dev").strip().rstrip("/")
    if not base.startswith("https://"): raise WorkspaceError("AI gateway must use HTTPS.")
    endpoint = base if base.endswith("/v1/chat") else base + "/v1/chat"
    body = json.dumps({"message": prompt[:5800], "history": context[:11800]}).encode()
    req = urllib.request.Request(endpoint, data=body, headers={"Content-Type": "application/json"}, method="POST")
    data = None
    for attempt in range(5):
        remaining = None if deadline is None else deadline - time.monotonic()
        if remaining is not None and remaining <= 0:
            raise WorkspaceError("Mission time budget exhausted before the AI request.")
        timeout = 150 if remaining is None else max(0.1, min(150, remaining))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
                data = json.loads(response.read(24000).decode("utf-8", errors="replace"))
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 425, 429, 500, 502, 503, 504) or attempt == 4:
                detail = ""
                try: detail = exc.read(1000).decode("utf-8", errors="replace")
                except Exception: pass
                raise WorkspaceError("AI gateway HTTP " + str(exc.code) + ": " + redact_model_context(detail)[:500])
            delay = min(2 ** (attempt + 1), 16)
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= delay:
                    raise WorkspaceError("Mission time budget exhausted while retrying the AI gateway.")
                delay = min(delay, remaining)
            time.sleep(delay)
        except urllib.error.URLError as exc:
            reason = exc.reason
            retryable = isinstance(reason, (socket.gaierror, TimeoutError, socket.timeout,
                                            ConnectionResetError, ConnectionAbortedError,
                                            BrokenPipeError, ssl.SSLEOFError))
            if isinstance(reason, ssl.SSLError):
                retryable = "unexpected eof" in str(reason).lower() or "eof occurred" in str(reason).lower()
            if not retryable or attempt == 4:
                raise WorkspaceError("AI gateway request failed: " + str(exc)[:400])
            delay = min(2 ** (attempt + 1), 16)
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= delay:
                    raise WorkspaceError("Mission time budget exhausted while retrying the AI gateway.")
                delay = min(delay, remaining)
            time.sleep(delay)
        except (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError,
                BrokenPipeError, ssl.SSLError) as exc:
            retryable = not isinstance(exc, ssl.SSLError) or "eof" in str(exc).lower()
            if not retryable or attempt == 4:
                raise WorkspaceError("AI gateway request failed: " + str(exc)[:400])
            delay = min(2 ** (attempt + 1), 16)
            if deadline is not None:
                remaining = deadline - time.monotonic()
                if remaining <= delay:
                    raise WorkspaceError("Mission time budget exhausted while retrying the AI gateway.")
                delay = min(delay, remaining)
            time.sleep(delay)
    if data is None:
        raise WorkspaceError("AI gateway did not return a response after bounded retries.")
    reply = data.get("reply") if isinstance(data, dict) else None
    if not isinstance(reply, str) or not reply.strip(): raise WorkspaceError("AI provider returned no patch proposal.")
    return reply.strip()


def parse_ai_patch(reply):
    summary, patch = "AI-generated improvement", ""
    try:
        data = json.loads(reply)
        if isinstance(data, dict):
            summary = str(data.get("summary") or summary)[:500]
            patch = data.get("patch") if isinstance(data.get("patch"), str) else ""
    except json.JSONDecodeError:
        pass
    if not patch:
        return summary, ""
    if "diff --git " in patch and not patch.startswith("diff --git "):
        patch = patch[patch.index("diff --git "):].strip()
    if not patch.startswith("diff --git ") or len(patch.encode()) > 6000:
        raise WorkspaceError("AI did not return a valid unified Git patch within 6 KiB.")
    return summary, patch


def commit_isolated_changes(target, mission, summary):
    tracked_changes = git(target, "diff", "--name-only").splitlines()
    untracked_changes = git(target, "ls-files", "--others", "--exclude-standard").splitlines()
    changed = sorted(set(tracked_changes + untracked_changes))
    if not changed:
        raise WorkspaceError("No isolated changes exist to commit.")
    for relative in changed:
        if not allowed_path(relative, mission["allowed_paths"]) or PROTECTED.search(relative):
            raise WorkspaceError("Refusing to commit a path outside the approved self-improvement scope.")
    git(target, "add", "--", *mission["allowed_paths"])
    env = os.environ.copy()
    env["GIT_AUTHOR_NAME"] = "JARVIS Self-Improvement"
    env["GIT_AUTHOR_EMAIL"] = "jarvis-self-improvement@local.invalid"
    env["GIT_COMMITTER_NAME"] = env["GIT_AUTHOR_NAME"]
    env["GIT_COMMITTER_EMAIL"] = env["GIT_AUTHOR_EMAIL"]
    message = "JARVIS self-improvement: " + re.sub(r"\s+", " ", summary).strip()[:100]
    result = subprocess.run(
        ["git", "commit", "-m", message], cwd=target, env=env,
        text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        timeout=120, check=False
    )
    if result.returncode:
        raise WorkspaceError("Could not create the local isolated improvement commit: " + result.stdout[-1800:])
    return changed, git(target, "rev-parse", "HEAD")


def autonomous_improve(request, mission):
    base = request.get("base_revision")
    if not isinstance(base, str): raise WorkspaceError("Verified base_revision is required.")
    target, branch = ensure_worktree(mission, base)
    deadline = time.monotonic() + mission["max_build_minutes"] * 60
    goal = str(mission.get("goal") or "Find and implement the highest-value safe JARVIS improvement.")
    checks = ["worker_tests", "android_unit", "android_build"]
    attempts, failure, summary = [], "", ""
    for number in range(1, 4):
        if time.monotonic() >= deadline: break
        extra = ""
        if failure:
            extra = "\nPrevious changes:\n" + git(target, "diff", "--", *mission["allowed_paths"])[:2500]
            extra += "\nTest failure evidence:\n" + failure[:2500]
        context = model_context(target, mission, extra)
        prompt = (
            "You are JARVIS's autonomous software engineering core. The user explicitly approved this internal improvement.\n"
            "Goal: " + goal + "\n"
            "Analyse the supplied real repository files and implement one concrete, evidence-backed improvement. Return a minimal production-quality unified Git patch. "
            "Do not invent APIs or files. Edit only these approved paths: " + ", ".join(mission["allowed_paths"]) + ". "
            "Never edit secrets, credentials, signing keys, generated files, deployment credentials or production infrastructure. "
            "No arbitrary shell commands, destructive actions or data exfiltration. If repairing a failed attempt, fix the supplied test failure. "
            "Return ONLY JSON with summary and patch keys. Patch must begin 'diff --git ', be <=6000 UTF-8 bytes and touch <="
            + str(mission["max_changed_files"]) + " files. If no safe improvement exists, return an empty patch."
        )
        summary, patch = parse_ai_patch(ask_model(prompt, context, deadline=deadline))
        if not patch:
            return {"ok": True, "operation": "autonomous", "status": "no_change",
                    "mission_id": mission["id"], "workspace": str(target), "branch": branch,
                    "base_revision": base, "revision": base, "summary": summary,
                    "changed_files": [], "attempts": attempts,
                    "evidence": "The AI found no safe, evidence-backed change for this mission. No files were modified."}
        applied = apply_patch({"patch": patch}, mission)
        minutes = max(1, int((deadline - time.monotonic()) / 60))
        result = validate({"checks": checks}, dict(mission, max_build_minutes=min(mission["max_build_minutes"], minutes)))
        attempts.append({"attempt": number, "summary": summary, "changed_files": applied.get("paths", []),
                         "validation_ok": bool(result.get("ok")), "validation": result.get("results", [])})
        if result.get("ok"):
            changed_files, commit_revision = commit_isolated_changes(target, mission, summary)
            return {"ok": True, "operation": "autonomous", "mission_id": mission["id"],
                    "workspace": str(target), "branch": branch, "base_revision": base,
                    "revision": commit_revision, "summary": summary,
                    "changed_files": changed_files, "attempts": attempts,
                    "evidence": "AI-generated scoped patch passed Worker tests, Android unit tests and Android build, then was committed locally in the isolated worktree. It was not pushed, merged or deployed."}
        failure = json.dumps(result.get("results", []), ensure_ascii=False)[-4500:]
    return {"ok": False, "operation": "autonomous", "mission_id": mission["id"],
            "workspace": str(target), "branch": branch,
            "changed_files": git(target, "diff", "--name-only").splitlines(), "attempts": attempts,
            "error": "No fully green result within the bounded repair/time budget; isolated changes retained for diagnosis.",
            "evidence": "Nothing was pushed, merged or deployed."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inspect", "apply", "validate", "autonomous"))
    parser.add_argument("--request", required=True, help="JSON request from the authenticated device task bridge")
    args = parser.parse_args()
    try:
        request = json.loads(args.request)
        if not isinstance(request, dict):
            raise WorkspaceError("Request must be a JSON object.")
        mission = validate_mission(request)
        result = {"inspect": inspect, "apply": apply_patch, "validate": validate, "autonomous": autonomous_improve}[args.operation](request, mission)
        print(json.dumps(result, separators=(",", ":")))
        return 0 if result.get("ok") else 2
    except (WorkspaceError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "operation": args.operation, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
