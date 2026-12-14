#!/usr/bin/env python3
"""JARVIS Termux companion agent. Executes a small, fixed set of safe project tasks."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import platform
import re
import secrets
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

VERSION = "0.1.0"
REPO = "Manekdm13/Jarvis-ai-android-"
OWNER = "Manekdm13"
TASK_PREFIX = "[JARVIS TASK]"
GATEWAY = "https://jarvis-ai-gateway.juttfaizan794.workers.dev"
CONFIG_DIR = Path.home() / ".config" / "jarvis-termux-agent"
CONFIG_FILE = CONFIG_DIR / "config.json"
STATE_FILE = CONFIG_DIR / "state.json"
ACTIVE_MISSION_FILE = CONFIG_DIR / "active_self_improvement_mission.json"
PROJECT = Path.home() / "Jarvis-ai-android-"
REDACT = [
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]{20,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(api[_-]?key|token|password|secret)(\s*[:=]\s*)[^\s,;]+"), r"\1\2[REDACTED]"),
]

def _is_retryable_network_error(exc) -> bool:
    """Retry only transient transport failures; never retry auth/config/TLS-cert errors."""
    if isinstance(exc, urllib.error.HTTPError):
        return exc.code in (408, 425, 429, 500, 502, 503, 504)
    if isinstance(exc, urllib.error.URLError):
        return _is_retryable_network_error(exc.reason)
    # Android/Termux mobile DNS can briefly return EAI_NONAME even for a
    # valid host. Retry name-resolution failures with the same bounded policy.
    if isinstance(exc, socket.gaierror):
        return True
    if isinstance(exc, (TimeoutError, socket.timeout, ConnectionResetError,
                        ConnectionAbortedError, BrokenPipeError, ssl.SSLEOFError)):
        return True
    if isinstance(exc, ssl.SSLError):
        message = str(exc).lower()
        return "unexpected eof" in message or "eof occurred" in message
    if isinstance(exc, OSError):
        return getattr(exc, "errno", None) in (32, 54, 104, 110, 111, 113)
    return False


def http_json(url: str, token: str | None = None, method: str = "GET", payload=None, *, timeout=25, max_attempts=5):
    data = None if payload is None else json.dumps(payload).encode()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "JARVIS-Termux-Agent/" + VERSION}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token

    # Mobile networks can briefly terminate TLS sockets. Retry only transient
    # transport/HTTP failures with bounded exponential backoff. HTTP 401/403,
    # 404 (legacy-route detection), certificate errors, and other permanent
    # failures are returned immediately to the existing caller logic.
    for attempt in range(max_attempts):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                raw = response.read(1_000_000)
                return json.loads(raw.decode("utf-8")) if raw else {}
        except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError,
                socket.timeout, ConnectionResetError, ConnectionAbortedError,
                BrokenPipeError, ssl.SSLError, OSError) as exc:
            if attempt >= max_attempts - 1 or not _is_retryable_network_error(exc):
                raise
            delay = min(2 ** (attempt + 1), 16)
            if isinstance(exc, urllib.error.HTTPError):
                retry_after = exc.headers.get("Retry-After")
                if retry_after and retry_after.isdigit():
                    delay = min(max(delay, int(retry_after)), 30)
            print(
                "Temporary network failure; retrying in "
                + str(delay) + "s (attempt " + str(attempt + 1)
                + "/" + str(max_attempts - 1) + ").",
                file=sys.stderr,
            )
            time.sleep(delay)

def describe_http_error(exc: urllib.error.HTTPError) -> str:
    """Identify the rejecting service and safe response details without leaking credentials."""
    parsed = urllib.parse.urlsplit(exc.url or "")
    endpoint = (parsed.netloc or "unknown-host") + (parsed.path or "/")
    try:
        raw = exc.read(4096).decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
            message = str(body.get("message") or body.get("error") or body.get("detail") or raw)
        except (json.JSONDecodeError, AttributeError):
            message = raw or exc.reason or "No response body"
    except Exception:
        message = str(exc.reason or "Unable to read response body")
    message = redact(message)
    details = []
    for header, label in (
        ("X-RateLimit-Remaining", "rate-limit-remaining"),
        ("X-RateLimit-Reset", "rate-limit-reset-unix"),
        ("Retry-After", "retry-after"),
        ("CF-Ray", "cf-ray"),
    ):
        value = exc.headers.get(header) if exc.headers else None
        if value:
            details.append(label + "=" + str(value))
    suffix = " (" + ", ".join(details) + ")" if details else ""
    return "HTTP " + str(exc.code) + " from " + endpoint + ": " + message[:700] + suffix


def redact(value: str) -> str:
    for pattern, replacement in REDACT:
        value = pattern.sub(replacement, value)
    return value[-3500:]

def load_config():
    if not CONFIG_FILE.exists():
        raise SystemExit("Agent is not configured. Run: python scripts/jarvis_termux_agent.py --setup")
    config = json.loads(CONFIG_FILE.read_text())
    if not config.get("device_id"):
        raise SystemExit("Agent config is incomplete. Run --setup again.")
    # One-time migration from the former shared-token config. The bootstrap
    # credential is removed after the Worker confirms device enrollment.
    if not config.get("device_token"):
        legacy_token = config.pop("token", None)
        if not legacy_token:
            raise SystemExit("Agent config has no device credential. Run --setup again.")
        config["bootstrap_token"] = legacy_token
        config["device_token"] = secrets.token_urlsafe(48)
        save_private(CONFIG_FILE, config)
    if not config.get("device_token"):
        raise SystemExit("Agent config is incomplete. Run --setup again.")
    return config

def save_private(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n")
    try:
        path.chmod(0o600)
        path.parent.chmod(0o700)
    except OSError:
        pass

def save_active_mission(payload):
    mission = payload.get("mission") if isinstance(payload, dict) else None
    if not isinstance(mission, dict) or mission.get("approved_by_user") is not True:
        raise RuntimeError("Only an explicitly approved mission can become the standing mission.")
    standing = dict(mission)
    standing["standing_authorization"] = True
    save_private(ACTIVE_MISSION_FILE, {
        "schema_version": 1, "state": "active", "mission": standing,
        "max_tasks": 2, "updated_at_ms": int(time.time() * 1000),
    })

def load_active_mission():
    if not ACTIVE_MISSION_FILE.exists():
        return None
    if ACTIVE_MISSION_FILE.is_symlink() or not ACTIVE_MISSION_FILE.is_file():
        raise RuntimeError("Standing mission state is not a safe regular file.")
    try:
        state = json.loads(ACTIVE_MISSION_FILE.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RuntimeError("Standing mission state is unreadable; refusing automatic execution.") from exc
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not isinstance(state.get("mission"), dict)
            or state["mission"].get("standing_authorization") is not True
            or state.get("state") not in ("active", "blocked")):
        raise RuntimeError("Standing mission state is invalid; refusing automatic execution.")
    return state

def clear_active_mission(expected_mission_id=None):
    if ACTIVE_MISSION_FILE.is_symlink():
        raise RuntimeError("Refusing to remove a symbolic-link mission state.")
    if expected_mission_id is not None:
        state = load_active_mission()
        if state is None or state["mission"].get("id") != expected_mission_id:
            raise RuntimeError("Pause request does not match the currently active mission.")
    ACTIVE_MISSION_FILE.unlink(missing_ok=True)

def device_auth_token(config):
    # Keep using the bootstrap credential with older Workers until they
    # explicitly confirm that per-device credentials are active.
    return config.get("bootstrap_token") or config["device_token"]

def setup():
    print("JARVIS Termux Agent setup")
    print("Enter the one-time device bridge token supplied in your private ChatGPT conversation.")
    token = getpass.getpass("Device bridge token (input hidden): ").strip()
    if len(token) < 32:
        raise SystemExit("Token must be at least 32 characters.")
    device_id = "termux-" + uuid.uuid4().hex[:12]
    gateway = input("Gateway URL [press Enter for configured default]: ").strip() or GATEWAY
    if not gateway.startswith("https://"):
        raise SystemExit("Gateway URL must use HTTPS.")
    save_private(CONFIG_FILE, {
        "gateway": gateway.rstrip("/"),
        "bootstrap_token": token,
        "device_token": secrets.token_urlsafe(48),
        "device_id": device_id,
    })
    save_private(STATE_FILE, {"completed_issues": []})
    print("Saved private configuration:", CONFIG_FILE)
    print("Device ID:", device_id)
    print("The token was not displayed or written to the terminal.")

def git(*args, timeout=90):
    return subprocess.run(["git", *args], cwd=PROJECT, text=True, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT, timeout=timeout, check=False)

def run_task(action: str, payload=None):
    payload = payload if isinstance(payload, dict) else {}
    if action == "termux_diagnostics":
        tools = {}
        for name in ("python", "node", "npm", "git", "java", "gradle", "adb"):
            p = subprocess.run(["sh", "-lc", "command -v " + name], text=True,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
            tools[name] = p.stdout.strip() or "not installed"
        return {"ok": True, "platform": platform.platform(), "python": sys.version.split()[0],
                "project_exists": PROJECT.is_dir(), "tools": tools}
    if action == "git_status":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found: " + str(PROJECT)}
        status = git("status", "--short", "--branch")
        head = git("log", "-1", "--format=%H %s")
        branch = git("branch", "--show-current")
        return {"ok": status.returncode == 0, "branch": branch.stdout.strip(),
                "head": head.stdout.strip(), "status": redact(status.stdout)}
    if action == "repo_inspect":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found"}
        revision = git("rev-parse", "HEAD")
        branch_name = git("branch", "--show-current")
        status = git("status", "--porcelain=v1", "--untracked-files=no")
        tracked = git("ls-files")
        if any(result.returncode != 0 for result in (revision, branch_name, status, tracked)):
            return {"ok": False, "error": "Git repository inspection failed; no repository changes were made."}
        paths = [line for line in tracked.stdout.splitlines() if line.strip()]
        extensions = {}
        top_level = {}
        for item in paths:
            suffix = Path(item).suffix.lower() or "[no extension]"
            extensions[suffix] = extensions.get(suffix, 0) + 1
            root = item.split("/", 1)[0]
            top_level[root] = top_level.get(root, 0) + 1
        return {
            "ok": True,
            "read_only": True,
            "revision": revision.stdout.strip(),
            "branch": branch_name.stdout.strip(),
            "working_tree_clean": not bool(status.stdout.strip()),
            "tracked_file_count": len(paths),
            "extension_counts": dict(sorted(extensions.items(), key=lambda pair: (-pair[1], pair[0]))[:20]),
            "top_level_counts": dict(sorted(top_level.items())),
            "tracked_path_sample": paths[:80],
            "note": "Read-only Git metadata inspection only; file contents, ignored files, and secrets were not read.",
        }
    if action == "repo_read_file":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found"}
        relative = payload.get("path")
        if not isinstance(relative, str) or not relative.strip() or len(relative) > 240:
            return {"ok": False, "error": "A valid repository-relative path is required."}
        candidate = Path(relative)
        if candidate.is_absolute() or any(part in ("..", "") for part in candidate.parts):
            return {"ok": False, "error": "Path must stay inside the repository."}
        blocked = re.compile(
            r"(^|/)(\.env([^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|secrets?([^/]*)?|credentials?([^/]*)?|"
            r"local\.properties|gradle\.properties|google-services\.json|[^/]+\.(pem|key|p12|pfx|keystore|jks|mobileprovision))$|"
            r"(^|/)(id_rsa|id_ed25519|authorized_keys)$",
            re.IGNORECASE,
        )
        normalized = candidate.as_posix()
        # Resolve symlink targets before applying filename-based exclusions.
        # This lets us report the real reason for a credential alias while
        # still refusing to read either the alias or its protected target.
        is_symlink = (PROJECT / candidate).is_symlink()
        if (blocked.search(normalized) and not is_symlink) or any(
            part.lower() in (".git", ".gradle", "build", "node_modules")
            for part in candidate.parts
        ):
            return {"ok": False, "error": "This path is excluded from source inspection."}
        resolved_root = PROJECT.resolve()
        resolved_file = (PROJECT / candidate).resolve()
        if resolved_root not in resolved_file.parents:
            return {"ok": False, "error": "Resolved path escapes the repository."}
        resolved_relative = resolved_file.relative_to(resolved_root).as_posix()
        if blocked.search(resolved_relative):
            return {"ok": False, "error": "Resolved target is an excluded credential/configuration file."}
        tracked = git("ls-files", "--error-unmatch", "--", normalized)
        if tracked.returncode != 0:
            return {"ok": False, "error": "Only tracked repository files can be inspected."}
        if not resolved_file.is_file():
            return {"ok": False, "error": "Tracked path is not a regular file."}
        if resolved_file.stat().st_size > 32_768:
            return {"ok": False, "error": "File exceeds the 32 KiB inspection limit."}
        try:
            source = resolved_file.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            return {"ok": False, "error": "File is not readable UTF-8 source text."}
        return {
            "ok": True,
            "read_only": True,
            "path": normalized,
            "revision": git("rev-parse", "HEAD").stdout.strip(),
            "content": redact(source)[:32_768],
            "truncated": len(source) > 32_768,
            "note": "Read-only tracked source inspection; excluded credential files and generated directories are not readable.",
        }
    if action == "git_fetch":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found"}
        p = git("fetch", "--prune", "origin", timeout=180)
        status = git("status", "--short", "--branch")
        return {"ok": p.returncode == 0, "fetch_output": redact(p.stdout),
                "status": redact(status.stdout), "exit_code": p.returncode}
    if action == "worker_tests":
        worker_dir = PROJECT / "worker"
        if not worker_dir.is_dir():
            return {"ok": False, "error": "worker/ directory not found"}
        results = []
        # This repository intentionally has no lockfile yet; install the declared
        # Worker dependencies before testing so a fresh Termux checkout is usable.
        install = subprocess.run(["npm", "install", "--no-audit", "--no-fund"],
                                 cwd=worker_dir, text=True, stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, timeout=900, check=False)
        results.append({"command": "npm install --no-audit --no-fund",
                        "exit_code": install.returncode, "output": redact(install.stdout)})
        if install.returncode:
            return {"ok": False, "steps": results}
        for command in (["npm", "test"], ["npm", "run", "typecheck"]):
            p = subprocess.run(command, cwd=worker_dir, text=True, stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=900, check=False)
            results.append({"command": " ".join(command), "exit_code": p.returncode,
                            "output": redact(p.stdout)})
            if p.returncode:
                break
        return {"ok": all(x["exit_code"] == 0 for x in results), "steps": results}
    if action == "self_improvement_workspace":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found"}
        operation = payload.get("operation")
        if operation == "pause_mission":
            mission = payload.get("mission")
            mission_id = mission.get("id") if isinstance(mission, dict) else None
            if not isinstance(mission_id, str) or not mission_id:
                return {"ok": False, "operation": "pause_mission", "error": "A mission ID is required to pause the active mission."}
            try:
                clear_active_mission(mission_id)
            except RuntimeError as exc:
                return {"ok": False, "operation": "pause_mission", "error": str(exc)}
            return {"ok": True, "operation": "pause_mission", "status": "paused",
                    "evidence": "The matching active mission was paused. Existing code and mission evidence were preserved."}
        if operation not in ("inspect", "apply", "validate", "autonomous", "plan_specialists", "execute_next_task", "run_mission", "start_or_resume_mission", "publish_draft_pr", "developer_create", "developer_inspect", "developer_write", "developer_validate"):
            return {"ok": False, "error": "Unsupported self-improvement workspace operation."}
        payload = dict(payload)
        if operation in ("inspect", "autonomous", "run_mission") and not payload.get("base_revision"):
            # Resolve the base on the enrolled device; Android never guesses a repository SHA.
            revision = git("rev-parse", "HEAD")
            if revision.returncode:
                return {"ok": False, "error": "Could not resolve the local repository HEAD: " + redact(revision.stdout)}
            payload["base_revision"] = revision.stdout.strip()
        adapter = PROJECT / "scripts" / "jarvis_self_improvement_workspace.py"
        if not adapter.is_file():
            return {"ok": False, "error": "Self-improvement workspace adapter is not installed."}
        request = json.dumps(payload, separators=(",", ":"))
        p = subprocess.run([sys.executable, str(adapter), operation, "--request", request],
                           cwd=PROJECT, text=True, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=1800, check=False)
        try:
            result = json.loads(p.stdout.splitlines()[-1]) if p.stdout.strip() else {}
        except (json.JSONDecodeError, IndexError):
            result = {"ok": False, "error": redact(p.stdout)}
        result["exit_code"] = p.returncode
        return result
    if action == "gradle_debug_build":
        if not PROJECT.is_dir():
            return {"ok": False, "error": "Project directory not found"}
        if not (PROJECT / "gradlew").exists():
            return {"ok": False, "error": "This repository has no gradlew wrapper. Android build on Termux is not configured; use GitHub Actions for the verified Android build."}
        p = subprocess.run(["./gradlew", "assembleDebug", "--no-daemon"], cwd=PROJECT, text=True,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=1800, check=False)
        return {"ok": p.returncode == 0, "exit_code": p.returncode, "output": redact(p.stdout)}
    return {"ok": False, "error": "Action is not allowlisted."}

def report(config, event_type, task_id=None, details=None):
    payload = {"device_id": config["device_id"], "event_type": event_type,
               "task_id": task_id, "details": details or {}}
    try:
        return http_json(config["gateway"] + "/v1/device/event", device_auth_token(config), "POST", payload, timeout=3, max_attempts=1)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # Compatibility with the currently deployed legacy Worker bridge.
        legacy = {"deviceId": config["device_id"], "eventType": event_type,
                  "taskId": task_id, "details": details or {}}
        legacy_token = config.get("bootstrap_token") or config["device_token"]
        return http_json(config["gateway"] + "/bridge/event", legacy_token, "POST", legacy)

def continue_active_mission(config):
    state = load_active_mission()
    if state is None or state.get("state") != "active":
        return
    mission = state["mission"]
    payload = {"operation": "start_or_resume_mission", "mission": mission,
               "max_tasks": min(2, max(1, int(state.get("max_tasks", 2))))}
    result = run_task("self_improvement_workspace", payload)
    mission_status = result.get("status")
    if result.get("ok") and mission_status == "paused":
        state["updated_at_ms"] = int(time.time() * 1000)
        save_private(ACTIVE_MISSION_FILE, state)
        report(config, "self_improvement_progress", mission.get("id"),
               {"status": "paused", "completed_in_batch": result.get("completed_in_batch", 0),
                "next_task": (result.get("next_task") or {}).get("id")})
    elif mission_status == "completed":
        clear_active_mission(mission.get("id"))
        report(config, "self_improvement_completed", mission.get("id"),
               {"status": "completed", "evidence": result.get("evidence", "")})
    else:
        state["state"] = "blocked"
        state["last_error"] = str(result.get("error") or "Mission did not complete a verified task")[:500]
        state["updated_at_ms"] = int(time.time() * 1000)
        save_private(ACTIVE_MISSION_FILE, state)
        report(config, "self_improvement_blocked", mission.get("id"),
               {"status": "blocked", "error": state["last_error"]})

def heartbeat(config):
    payload = {"device_id": config["device_id"], "name": "Android Termux",
               "agent_version": VERSION, "platform": platform.platform()}
    bootstrap_token = config.get("bootstrap_token")
    if bootstrap_token:
        payload["device_token"] = config["device_token"]
        auth_token = bootstrap_token
    else:
        auth_token = config["device_token"]
    try:
        result = http_json(config["gateway"] + "/v1/device/heartbeat", auth_token, "POST", payload)
        if bootstrap_token and result.get("auth_mode") == "device_scoped":
            config.pop("bootstrap_token", None)
            save_private(CONFIG_FILE, config)
            print("Device enrolled with its own private credential; bootstrap token discarded.")
        return result
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        # Legacy heartbeat both registers the device and refreshes last_seen_at.
        legacy = {"deviceId": config["device_id"], "name": "Android Termux"}
        legacy_token = bootstrap_token or config["device_token"]
        return http_json(config["gateway"] + "/bridge/heartbeat", legacy_token, "POST", legacy)

def get_tasks():
    url = "https://api.github.com/repos/" + REPO + "/issues?state=open&per_page=100"
    try:
        return http_json(url)
    except urllib.error.HTTPError as exc:
        if exc.code == 403:
            # The public GitHub API permits only 60 unauthenticated requests/hour.
            # Report the actual rate-limit/permission reason instead of retrying
            # a permanent denial every poll cycle.
            remaining = exc.headers.get("X-RateLimit-Remaining", "unknown")
            reset = exc.headers.get("X-RateLimit-Reset", "unknown")
            retry_after = exc.headers.get("Retry-After", "unknown")
            try:
                body = json.loads(exc.read(4096).decode("utf-8", errors="replace"))
                message = str(body.get("message", "GitHub denied the Issues API request"))
            except Exception:
                message = "GitHub denied the Issues API request"
            raise RuntimeError(
                "GitHub Issues API HTTP 403: " + message
                + " (rate-limit remaining=" + remaining
                + ", reset-unix=" + reset
                + ", retry-after=" + retry_after + "). "
                + "If this is not a rate limit, check repository visibility and token permissions."
            ) from None
        raise

def load_state():
    if not STATE_FILE.exists():
        return {"completed_issues": []}
    return json.loads(STATE_FILE.read_text())

def create_pairing_code(config):
    """Create a short-lived one-time code for the owner to enter in the Android app."""
    payload = {"device_id": config["device_id"]}
    result = http_json(
        config["gateway"] + "/v1/device/pairing/challenge",
        config["device_token"],
        "POST",
        payload,
    )
    code = str(result.get("pairing_code") or "")
    if not result.get("ok") or len(code) < 40:
        raise RuntimeError("Worker did not return a valid one-time pairing code.")
    print("Android pairing code (valid for five minutes):")
    print(code)
    print("Enter this code in JARVIS Android settings. It can be used only once.")
    print("Device ID:", config["device_id"])


def get_device_task(config):
    url = config["gateway"] + "/v1/device/tasks/next?device_id=" + urllib.parse.quote(config["device_id"])
    return http_json(url, device_auth_token(config))



def renew_device_task_claim(config, task_id, claim_token):
    """Extend the D1 claim only while this device still owns its live lease."""
    payload = {"device_id": config["device_id"], "task_id": task_id, "claim_token": claim_token}
    return http_json(config["gateway"] + "/v1/device/tasks/renew",
                     device_auth_token(config), "POST", payload, timeout=3, max_attempts=1)


def _start_task_lease_heartbeat(config, task_id, claim_token, interval=120):
    """Renew a running task lease in the background until execution ends."""
    stop = threading.Event()

    def keep_lease_alive():
        while not stop.wait(interval):
            try:
                response = renew_device_task_claim(config, task_id, claim_token)
                if not response.get("ok"):
                    print("Task lease renewal was not confirmed for " + task_id, file=sys.stderr)
            except Exception as exc:
                print("Task lease renewal failed: " + redact(str(exc)), file=sys.stderr)

    thread = threading.Thread(target=keep_lease_alive, name="jarvis-task-lease-" + task_id[:8], daemon=True)
    thread.start()
    return stop, thread

def process_device_task(config, task):
    task_id = str(task.get("id") or "").strip()
    action = task.get("action")
    allowed = {"termux_diagnostics", "git_status", "repo_inspect", "repo_read_file", "git_fetch", "worker_tests", "gradle_debug_build", "self_improvement_workspace"}
    if not task_id or action not in allowed:
        raise RuntimeError("The device queue returned an invalid task or a non-allowlisted action.")
    claim_token = str(task.get("claim_token") or "").strip()
    if len(claim_token) < 32:
        raise RuntimeError("The device queue returned a task without a valid claim token.")
    report(config, "task_started", task_id, {"action": action, "source": "d1_queue"})
    stop_heartbeat, heartbeat_thread = _start_task_lease_heartbeat(config, task_id, claim_token)
    try:
        os.environ["JARVIS_AI_GATEWAY_URL"] = config["gateway"]
        task_payload = task.get("payload") if isinstance(task.get("payload"), dict) else {}
        result = run_task(action, task_payload)
        status = "completed" if result.get("ok") else "failed"
        if action == "self_improvement_workspace":
            operation = task_payload.get("operation")
            if operation == "start_or_resume_mission":
                mission_status = result.get("status")
                if result.get("ok") and mission_status == "paused":
                    save_active_mission(task_payload)
                elif mission_status == "completed":
                    mission = task_payload.get("mission")
                    mission_id = mission.get("id") if isinstance(mission, dict) else None
                    clear_active_mission(mission_id)
                elif not result.get("ok") or mission_status in ("failed", "blocked"):
                    mission = task_payload.get("mission")
                    if isinstance(mission, dict) and mission.get("approved_by_user") is True:
                        standing = dict(mission, standing_authorization=True)
                        save_private(ACTIVE_MISSION_FILE, {
                            "schema_version": 1, "state": "blocked", "mission": standing,
                            "max_tasks": 2, "last_error": str(result.get("error") or "Mission blocked")[:500],
                            "updated_at_ms": int(time.time() * 1000),
                        })
    except Exception as exc:
        result = {"ok": False, "error": redact(str(exc))}
        status = "failed"
    finally:
        stop_heartbeat.set()
        heartbeat_thread.join(timeout=5)
    payload = {"device_id": config["device_id"], "task_id": task_id,
               "claim_token": claim_token, "status": status, "result": {"action": action, **result}}
    http_json(config["gateway"] + "/v1/device/tasks/result", device_auth_token(config), "POST", payload)
    print("Processed D1 task:", task_id, "action:", action, "status:", status)


def process_pending(config):
    # Prefer the authenticated D1 queue. A 404 means the Worker deployment
    # has not caught up with this agent yet; retain the GitHub Issues fallback.
    try:
        queued = get_device_task(config)
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise
        queued = None
    if isinstance(queued, dict) and queued.get("ok") is True:
        # A successful D1 response means the authenticated queue is active.
        # An empty queue is a normal idle state, not a reason to fall back to
        # unauthenticated GitHub Issues polling (which is rate-limited to 60/hour).
        if isinstance(queued.get("task"), dict):
            process_device_task(config, queued["task"])
        else:
            continue_active_mission(config)
        return

    state = load_state()
    completed = set(int(x) for x in state.get("completed_issues", []))
    issues = get_tasks()
    candidates = []
    for issue in issues:
        if issue.get("pull_request") or issue.get("state") != "open":
            continue
        if (issue.get("user") or {}).get("login", "").lower() != OWNER.lower():
            continue
        if not (issue.get("title") or "").startswith(TASK_PREFIX):
            continue
        if int(issue["number"]) not in completed:
            candidates.append(issue)
    for issue in sorted(candidates, key=lambda item: item["number"]):
        number = int(issue["number"])
        try:
            task = json.loads(issue.get("body") or "{}")
        except json.JSONDecodeError:
            report(config, "task_failed", str(number), {"error": "Task body must be JSON."})
            completed.add(number)
            save_private(STATE_FILE, {"completed_issues": sorted(completed)[-500:]})
            continue
        action = task.get("action") if isinstance(task, dict) else None
        if action not in {"termux_diagnostics", "git_status", "repo_inspect", "repo_read_file", "git_fetch", "worker_tests", "gradle_debug_build"}:
            report(config, "task_failed", str(number), {"error": "Task action is not allowlisted."})
            completed.add(number)
            save_private(STATE_FILE, {"completed_issues": sorted(completed)[-500:]})
            continue
        report(config, "task_started", str(number), {"action": action, "issue": number})
        try:
            result = run_task(action)
            report(config, "task_finished" if result.get("ok") else "task_failed",
                   str(number), {"action": action, "result": result})
        except Exception as exc:
            report(config, "task_failed", str(number), {"action": action, "error": redact(str(exc))})
        completed.add(number)
        save_private(STATE_FILE, {"completed_issues": sorted(completed)[-500:]})
        print("Processed issue #", number, "action:", action)

def main():
    parser = argparse.ArgumentParser(description="JARVIS safe Termux task agent")
    parser.add_argument("--setup", action="store_true", help="securely configure the device token")
    parser.add_argument("--once", action="store_true", help="poll once and exit")
    parser.add_argument("--pairing-code", action="store_true", help="create a one-time Android pairing code and exit")
    parser.add_argument("--interval", type=int, default=300, help="poll interval in seconds (default 5 minutes to stay below GitHub unauthenticated API limits)")
    args = parser.parse_args()
    if args.setup:
        setup()
        return
    config = load_config()
    try:
        heartbeat(config)
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 403):
            raise SystemExit(
                "JARVIS device bridge rejected this token (HTTP "
                + str(exc.code) + "). The saved token is invalid or has been rotated. "
                "Run: python scripts/jarvis_termux_agent.py --setup "
                "and enter the current device bridge token. Do not paste the token into chat."
            ) from None
        raise SystemExit(
            "JARVIS could not complete its startup heartbeat (HTTP "
            + str(exc.code) + "). Check the gateway URL and try again."
        ) from None
    except urllib.error.URLError as exc:
        raise SystemExit(
            "JARVIS could not reach the device gateway. Check your internet connection "
            "and configured gateway URL, then try again."
        ) from None
    if args.pairing_code:
        try:
            create_pairing_code(config)
        except Exception as exc:
            raise SystemExit("Could not create Android pairing code: " + redact(str(exc))) from None
        return
    report(config, "agent_started", details={"agent_version": VERSION})
    print("JARVIS Termux agent connected. Polling the authenticated D1 queue (GitHub Issues fallback enabled).")
    try:
        while True:
            try:
                heartbeat(config)
                process_pending(config)
            except urllib.error.HTTPError as exc:
                print("Network/API error:", describe_http_error(exc), file=sys.stderr)
                if exc.code in (401, 403):
                    print(
                        "Authorization failures are not retried. Check whether the rejection came "
                        "from the Cloudflare device bridge or GitHub API using the endpoint above.",
                        file=sys.stderr,
                    )
            except Exception as exc:
                print("Agent error:", redact(str(exc)), file=sys.stderr)
                try: report(config, "poll_error", details={"error": redact(str(exc))})
                except Exception: pass
            if args.once:
                break
            time.sleep(max(15, min(args.interval, 300)))
    except KeyboardInterrupt:
        # Ctrl+C is an intentional local shutdown. Do not make a network call
        # from finally: a disconnected mobile network could otherwise keep the
        # process alive through the HTTP retry/backoff window.
        pass
    finally:
        print("JARVIS Termux agent stopped.")

if __name__ == "__main__":
    main()
