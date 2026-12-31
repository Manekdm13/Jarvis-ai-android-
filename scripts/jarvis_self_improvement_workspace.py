#!/usr/bin/env python3
"""Isolated, approval-gated workspace for JARVIS self-improvement missions.

This adapter never merges, pushes, deploys, or edits the primary checkout.
Requests are JSON objects supplied by the authenticated Termux task bridge.
"""
from __future__ import annotations

import argparse
import base64
import fcntl
import hashlib
import importlib.util
import json
import os
import re
import socket
import ssl
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACES = Path(os.environ.get("JARVIS_SELF_IMPROVEMENT_WORKSPACES", str(Path.home() / ".jarvis" / "self-improvement-workspaces"))).expanduser()
MISSION_ID = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")
MIN_CONTINUOUS_CYCLE_INTERVAL_MS = 30 * 60 * 1000
PROTECTED = re.compile(
    r"(^|/)(\.git|\.env([^/]*)?|\.npmrc|\.pypirc|\.netrc|\.git-credentials|"
    r"secrets?([^/]*)?|credentials?([^/]*)?|local\.properties|gradle\.properties|"
    r"google-services\.json|id_rsa|id_ed25519|authorized_keys)(/|$)|"
    r"\.(pem|key|p12|pfx|keystore|jks|mobileprovision)$",
    re.IGNORECASE,
)
BASE_VALIDATION_CHECKS = ["python_tests"]
SECURE_GUEST_PROFILES = {"python_tests": "python-tests", "python_compile": "python-compile", "worker_specialist_tests": "worker-specialists"}
WORKER_VALIDATION_CHECKS = ["worker_tests"]
ANDROID_VALIDATION_CHECKS = ["android_unit", "android_build"]


def normalize_patch_file_separators(patch_text: str) -> str:
    """Remove model-added blank separators between adjacent unified-diff files.

    Git's apply parser expects the next diff header immediately after the
    previous file block. Preserve blank lines inside hunks and file content;
    normalize only whitespace directly before a new file header.
    """
    if not isinstance(patch_text, str):
        raise WorkspaceError("Patch content must be text.")
    return re.sub(r"\n[ \t]*\n(?=diff --git )", "\n", patch_text)

def validation_checks_for_paths(paths):
    """Select only suites affected by the changed source paths.

    Python-only engine changes can use the currently implemented fixed guest
    profile. Worker and Android changes retain their own required suites; they
    are never silently represented as Python validation.
    """
    normalized = [Path(str(path)).as_posix() for path in paths if isinstance(path, str)]
    worker_changed = any(path.startswith("worker/") for path in normalized)
    android_changed = any(
        path.startswith(("app/", "gradle/", "buildSrc/")) or
        path in {
            "gradlew", "build.gradle", "build.gradle.kts",
            "settings.gradle", "settings.gradle.kts",
            ".github/workflows/android.yml",
        }
        for path in normalized
    )
    checks = list(BASE_VALIDATION_CHECKS)
    if worker_changed:
        checks.extend(WORKER_VALIDATION_CHECKS)
    if android_changed:
        checks.extend(ANDROID_VALIDATION_CHECKS)
    return checks


def android_sdk_configured():
    return any(
        os.environ.get(key) and Path(os.environ[key]).is_dir()
        for key in ("ANDROID_HOME", "ANDROID_SDK_ROOT")
    )


CHECKS = {
    # Guest profiles are fixed inside the immutable image; no request-supplied argv.
    "python_tests": [[sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"]],
    "python_compile": [[sys.executable, "-m", "compileall", "-q", "-f", "."]],
    # Dependency-free specialist acceptance runs inside the pinned Node 24 guest.
    "worker_specialist_tests": [["/usr/bin/node", "--jitless", "--no-expose-wasm", "--test",
                                 "worker/test/specialist_execution.integration.test.mjs"]],
    # The isolated worktree root is the Android repository; the Node project lives in worker/.
    # npm --prefix ensures validation executes the actual Worker package scripts.
    "worker_tests": [["npm", "--prefix", "worker", "test"],
                     ["npm", "--prefix", "worker", "run", "typecheck"]],
    "android_unit": [["./gradlew", "testDebugUnitTest", "--no-daemon"]],
    "android_build": [["./gradlew", "assembleDebug", "--no-daemon"]],
}


class WorkspaceError(RuntimeError):
    pass


MISSION_LEDGER_ROOT = Path(os.environ.get("JARVIS_MISSION_STORE", str(Path.home() / ".jarvis" / "missions"))).expanduser()
_LEDGER_SPEC = importlib.util.spec_from_file_location(
    "jarvis_engineering_mission_ledger", Path(__file__).with_name("jarvis_engineering_mission_ledger.py")
)
if _LEDGER_SPEC is None or _LEDGER_SPEC.loader is None:
    raise RuntimeError("Durable mission ledger module is unavailable.")
_LEDGER = importlib.util.module_from_spec(_LEDGER_SPEC)
_LEDGER_SPEC.loader.exec_module(_LEDGER)

_ROADMAP_SPEC = importlib.util.spec_from_file_location(
    "jarvis_specialist_roadmap", Path(__file__).with_name("jarvis_specialist_roadmap.py")
)
if _ROADMAP_SPEC is None or _ROADMAP_SPEC.loader is None:
    raise RuntimeError("Canonical 21-specialist roadmap is unavailable.")
_ROADMAP = importlib.util.module_from_spec(_ROADMAP_SPEC)
_ROADMAP_SPEC.loader.exec_module(_ROADMAP)

_EVALUATOR_SPEC = importlib.util.spec_from_file_location(
    "jarvis_self_improvement_evaluator", Path(__file__).with_name("jarvis_self_improvement_evaluator.py")
)
if _EVALUATOR_SPEC is None or _EVALUATOR_SPEC.loader is None:
    raise RuntimeError("Self-improvement evaluator module is unavailable.")
_EVALUATOR = importlib.util.module_from_spec(_EVALUATOR_SPEC)
_EVALUATOR_SPEC.loader.exec_module(_EVALUATOR)

_GROWTH_SPEC = importlib.util.spec_from_file_location(
    "jarvis_capability_growth", Path(__file__).with_name("jarvis_capability_growth.py")
)
if _GROWTH_SPEC is None or _GROWTH_SPEC.loader is None:
    raise RuntimeError("Capability growth engine module is unavailable.")
_GROWTH = importlib.util.module_from_spec(_GROWTH_SPEC)
_GROWTH_SPEC.loader.exec_module(_GROWTH)

_ORCHESTRATOR_SPEC = importlib.util.spec_from_file_location(
    "jarvis_three_engine_orchestrator", Path(__file__).with_name("jarvis_three_engine_orchestrator.py")
)
if _ORCHESTRATOR_SPEC is None or _ORCHESTRATOR_SPEC.loader is None:
    raise RuntimeError("Three-engine orchestration module is unavailable.")
_ORCHESTRATOR = importlib.util.module_from_spec(_ORCHESTRATOR_SPEC)
_ORCHESTRATOR_SPEC.loader.exec_module(_ORCHESTRATOR)

_TRUST_SPEC = importlib.util.spec_from_file_location(
    "jarvis_trust_providers", Path(__file__).with_name("jarvis_trust_providers.py")
)
if _TRUST_SPEC is None or _TRUST_SPEC.loader is None:
    raise RuntimeError("Capability trust-provider module is unavailable.")
_TRUST = importlib.util.module_from_spec(_TRUST_SPEC)
_TRUST_SPEC.loader.exec_module(_TRUST)


def _build_capability_growth_engine():
    """Connect real independent trust verifiers; keep capability promotion fail-closed.

    Missing external issuers must not disable ordinary self-improvement or
    specialist execution. They only keep candidate validation/promotion dormant
    until the trusted runtime is provisioned.
    """
    try:
        attestation_verifier, approval_verifier, permission_verifier = (
            _TRUST.build_trust_verifiers()
        )
        trust_status = "configured"
    except _TRUST.TrustProviderError as exc:
        reason = str(exc)

        def unavailable_attestation(_attestation):
            return False

        def unavailable_approval(_reference, _record):
            return False

        def unavailable_permission(_scope, _granted_scopes):
            return False

        attestation_verifier = unavailable_attestation
        approval_verifier = unavailable_approval
        permission_verifier = unavailable_permission
        trust_status = "unavailable: " + reason

    engine = _GROWTH.CapabilityGrowthEngine(
        MISSION_LEDGER_ROOT / "capability-growth",
        attestation_verifier=attestation_verifier,
        approval_verifier=approval_verifier,
        permission_verifier=permission_verifier,
    )
    return engine, trust_status


_PATCH_REVIEW_SPEC = importlib.util.spec_from_file_location(
    "jarvis_patch_review", Path(__file__).with_name("jarvis_patch_review.py")
)
if _PATCH_REVIEW_SPEC is None or _PATCH_REVIEW_SPEC.loader is None:
    raise RuntimeError("Pre-test patch review module is unavailable.")
_PATCH_REVIEW = importlib.util.module_from_spec(_PATCH_REVIEW_SPEC)
_PATCH_REVIEW_SPEC.loader.exec_module(_PATCH_REVIEW)


def ledger_start(mission: dict, base_revision: str, branch: str) -> dict:
    mission_id = mission["id"]
    path = MISSION_LEDGER_ROOT / (mission_id + ".json")
    goal = str(mission.get("goal") or "Implement one safe, evidence-backed JARVIS improvement.")
    resumed_after_interruption = False
    if path.exists():
        record = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
        if record.get("goal") != goal:
            raise WorkspaceError("Mission ID already belongs to a different engineering goal.")
        task = next((item for item in record["tasks"] if item["id"] == "implement"), None)
        if task is None:
            raise WorkspaceError("Existing mission ledger has no compatible implementation task.")
        if task["status"] == "completed":
            raise WorkspaceError("This mission is already completed; use a new mission ID for new work.")
        if task["status"] == "cancelled":
            raise WorkspaceError(
                "This mission was cancelled; create a new mission ID and obtain fresh approval."
            )
        if task["status"] in ("running", "failed", "blocked"):
            resumed_after_interruption = task["status"] == "running"
            record = _LEDGER.transition_task(
                mission_id, "implement", "pending", expected_revision=record["revision"],
                checkpoint={"resume_reason": "previous process ended before mission completion"},
                root=MISSION_LEDGER_ROOT,
            )
    else:
        record = _LEDGER.create_mission(
            mission_id, goal, [{"id": "implement", "title": goal[:300]}],
            approved_by_user=mission.get("approved_by_user") is True, root=MISSION_LEDGER_ROOT,
        )
    return _LEDGER.transition_task(
        mission_id, "implement", "running", expected_revision=record["revision"],
        checkpoint={"phase": "workspace_created", "base_revision": base_revision, "branch": branch,
                    "resume_reason": "previous process ended before mission completion" if resumed_after_interruption else None},
        root=MISSION_LEDGER_ROOT,
    )


def ledger_checkpoint(mission_id: str, checkpoint: dict, evidence: dict | None = None) -> dict:
    record = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
    return _LEDGER.transition_task(
        mission_id, "implement", "running", expected_revision=record["revision"],
        checkpoint=checkpoint, evidence=evidence, root=MISSION_LEDGER_ROOT,
    )


def ledger_finish(mission_id: str, status: str, checkpoint: dict, evidence: dict) -> dict:
    record = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
    return _LEDGER.transition_task(
        mission_id, "implement", status, expected_revision=record["revision"],
        checkpoint=checkpoint, evidence=evidence, root=MISSION_LEDGER_ROOT,
    )


# Build/test subprocesses execute model-generated project code. Never inherit the
# parent process environment wholesale: CI, gateway, cloud and package credentials
# must not become ambient variables in that code. Keep only toolchain/runtime paths.
_SUBPROCESS_ENV_KEYS = (
    "PATH", "HOME", "TMPDIR", "TMP", "TEMP", "LANG", "LC_ALL", "TERM", "CI",
    "JAVA_HOME", "ANDROID_HOME", "ANDROID_SDK_ROOT", "ANDROID_USER_HOME",
    "ANDROID_NDK_HOME", "ANDROID_NDK_ROOT", "GRADLE_USER_HOME",
)
def _safe_subprocess_environment() -> dict[str, str]:
    environment = {key: os.environ[key] for key in _SUBPROCESS_ENV_KEYS if os.environ.get(key)}
    # Prevent inherited Git configuration and interactive credential helpers from
    # silently supplying credentials to commands launched inside the worktree.
    environment["PYTHONDONTWRITEBYTECODE"] = "1"
    environment["GIT_CONFIG_NOSYSTEM"] = "1"
    environment["GIT_CONFIG_GLOBAL"] = os.devnull
    environment["GIT_TERMINAL_PROMPT"] = "0"
    environment["GCM_INTERACTIVE"] = "Never"
    return environment


def run(args: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=timeout, check=False,
                              env=_safe_subprocess_environment())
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
    if not isinstance(mission, dict):
        raise WorkspaceError("An explicitly user-approved mission envelope is required.")
    mission_id = mission.get("id")
    if not isinstance(mission_id, str) or not MISSION_ID.fullmatch(mission_id):
        raise WorkspaceError("Invalid mission ID.")
    now_ms = int(time.time() * 1000)
    standing = mission.get("standing_authorization") is True
    if standing:
        # Standing authority is accepted only for a mission already created from
        # an explicitly approved, authenticated device dispatch and persisted in
        # the private local ledger. A model-generated boolean alone is insufficient.
        try:
            persisted = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
        except Exception as exc:
            raise WorkspaceError("Standing authorization has no trusted persisted mission record.") from exc
        if persisted.get("approved_by_user") is not True or persisted.get("authorization_revoked") is True:
            raise WorkspaceError("Standing mission authorization is missing or revoked.")
        approved_scope = persisted.get("authorization")
        if not isinstance(approved_scope, dict):
            raise WorkspaceError("Standing mission has no persisted approval scope; explicit re-approval is required.")
        for field in ("allowed_paths", "max_changed_files", "max_build_minutes"):
            if mission.get(field, 1 if field == "max_changed_files" else 10 if field == "max_build_minutes" else None) != approved_scope.get(field):
                raise WorkspaceError("Standing mission request changed its approved " + field + ".")
        # Use the immutable values stored with the original user-approved ledger
        # record, never caller/model-supplied scope or resource limits.
        mission = dict(mission)
        mission.update(approved_scope)
        mission["approved_by_user"] = True
    else:
        if mission.get("approved_by_user") is not True:
            raise WorkspaceError("An explicitly user-approved mission envelope is required.")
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


def plan_specialists(request: dict, mission: dict) -> dict:
    """Persist the canonical 21-specialist roadmap as a durable mission DAG."""
    plan = _ROADMAP.build_mission_plan()
    record = _LEDGER.create_mission(
        mission["id"], plan["goal"], plan["tasks"],
        approved_by_user=mission.get("approved_by_user") is True,
        root=MISSION_LEDGER_ROOT,
        authorization={
            "allowed_paths": mission["allowed_paths"],
            "max_changed_files": mission.get("max_changed_files", 1),
            "max_build_minutes": mission.get("max_build_minutes", 10),
        },
    )
    first = _LEDGER.next_ready_task(record)
    return {
        "ok": True, "operation": "plan_specialists",
        "mission_id": mission["id"], "status": record["status"],
        "revision": record["revision"], "task_count": len(record["tasks"]),
        "specialist_count": plan["specialist_count"],
        "next_task": first, "goal": plan["goal"],
        "evidence": "The canonical 21-specialist plan and repository-intelligence prerequisite were persisted to the durable mission ledger. This creates the plan only; it does not claim any specialist has been implemented.",
    }

def _continuous_state_path(mission_id: str) -> Path:
    return MISSION_LEDGER_ROOT / (mission_id + ".continuous.json")


def _load_continuous_state(mission_id: str) -> dict:
    path = _continuous_state_path(mission_id)
    if not path.exists():
        return {"schema_version": 1, "cycle_count": 0, "improvement_count": 0, "current_cycle_id": None, "latest_revision": None, "last_cycle_completed_at_ms": 0}
    if path.is_symlink() or not path.is_file():
        raise WorkspaceError("Continuous-improvement state is not a safe regular file.")
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError("Continuous-improvement state is unreadable.") from exc
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not isinstance(state.get("cycle_count"), int)
            or state["cycle_count"] < 0):
        raise WorkspaceError("Continuous-improvement state has an invalid structure.")
    state.setdefault("improvement_count", 0)
    if not isinstance(state["improvement_count"], int) or state["improvement_count"] < 0 or state["improvement_count"] > state["cycle_count"]:
        raise WorkspaceError("Continuous-improvement count is invalid.")
    cycle_id = state.get("current_cycle_id")
    if cycle_id is not None and (not isinstance(cycle_id, str) or not MISSION_ID.fullmatch(cycle_id)):
        raise WorkspaceError("Continuous-improvement cycle ID is invalid.")
    return state


def _save_continuous_state(mission_id: str, state: dict) -> None:
    path = _continuous_state_path(mission_id)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise WorkspaceError("Refusing to write continuous-improvement state through a symbolic link.")
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(state, separators=(",", ":")), encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(path)
    os.chmod(path, 0o600)


def _execute_evaluated_specialist_cycle(request: dict, mission: dict, root_record: dict,
                                        decision: dict, cycle_id: str, base_revision: str) -> dict:
    """Turn an evaluator-selected roadmap weakness into one real specialist execution."""
    selected = decision.get("selected")
    if not isinstance(selected, dict):
        return autonomous_improve({"base_revision": base_revision}, dict(
            mission, id=cycle_id, goal=decision["objective"], evaluation_decision=decision
        ))

    target_id = selected.get("target_id")
    source_task = next((item for item in root_record.get("tasks", [])
                        if isinstance(item, dict) and item.get("id") == target_id), None)
    if source_task is None:
        raise WorkspaceError("Evaluator selected a specialist that is absent from the durable roadmap ledger.")
    title = str(source_task.get("title") or target_id)[:300]
    goal = str(decision.get("objective") or "Repair evidence gap for specialist " + str(target_id))[:2000]
    cycle_path = MISSION_LEDGER_ROOT / (cycle_id + ".json")
    if cycle_path.exists():
        cycle_record = _LEDGER.load_mission(cycle_id, MISSION_LEDGER_ROOT)
        if cycle_record.get("goal") != goal:
            raise WorkspaceError("Evaluator cycle ID is already bound to a different specialist objective.")
        cycle_task = next((item for item in cycle_record.get("tasks", [])
                           if item.get("id") == "implement"), None)
        if cycle_task is None:
            raise WorkspaceError("Existing specialist repair cycle has no implementation task.")
        if cycle_task.get("status") in ("failed", "blocked"):
            _LEDGER.transition_task(
                cycle_id, "implement", "pending", expected_revision=cycle_record["revision"],
                checkpoint={"resume_reason": "retry evaluator-selected specialist after failed validation"},
                root=MISSION_LEDGER_ROOT,
            )
    else:
        authorization = root_record.get("authorization")
        if not isinstance(authorization, dict):
            raise WorkspaceError("Standing specialist mission has no persisted approval scope.")
        _LEDGER.create_mission(
            cycle_id, goal,
            [{"id": "implement", "title": ("Specialist " + str(target_id) + ": " + title +
                                               ". Evaluator objective: " + goal)[:300]}],
            approved_by_user=True, root=MISSION_LEDGER_ROOT, authorization=authorization,
        )

    # The canonical repository index is created by the approved 21-specialist
    # mission. Reuse its bounded, secret-filtered output for the repair cycle.
    source_index = MISSION_LEDGER_ROOT / (mission["id"] + ".repository-index.json")
    if not source_index.is_file() or source_index.is_symlink():
        raise WorkspaceError("The approved specialist mission has no safe persisted repository index.")
    if source_index.stat().st_size > 1_000_000:
        raise WorkspaceError("Persisted repository index exceeds the bounded executor context.")
    try:
        index = json.loads(source_index.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise WorkspaceError("Persisted repository index is unreadable.") from exc
    _persist_repository_index(cycle_id, index)
    cycle_mission = dict(mission, id=cycle_id, goal=goal,
                         evaluation_decision=decision,
                         specialist_target_id=str(target_id))
    result = execute_next_task({"base_revision": base_revision}, cycle_mission)
    changed_files = result.get("changed_files", [])
    capability_candidate = None
    if result.get("ok") is True and result.get("status") == "completed" and isinstance(changed_files, list):
        target_slug = re.sub(r"[^a-z0-9-]+", "-", str(target_id).lower()).strip("-")
        target_slug = (target_slug or "specialist")[:38].strip("-")
        candidate_name = target_slug + "-" + hashlib.sha256(cycle_id.encode("utf-8")).hexdigest()[:8]
        capability_candidate = {
            "manifest": {
                "name": candidate_name,
                "version": "1.0.0",
                "description": goal[:500],
                "required_scopes": ["jarvis:internal"],
            },
            "workspace": str(workspace_for(cycle_mission)),
            "changed_files": changed_files,
        }
    return {
        "ok": bool(result.get("ok")),
        "status": result.get("status", "failed"),
        "revision": result.get("revision"),
        # Bind candidate packaging to the exact isolated workspace used for validation.
        "workspace": str(workspace_for(cycle_mission)),
        "changed_files": changed_files,
        "capability_candidate": capability_candidate,
        "attempts": result.get("attempts", []),
        "validation_attempt_id": result.get("validation_attempt_id"),
        "validation_receipt_sha256": result.get("validation_receipt_sha256"),
        "validation_workspace_digest": result.get("validation_workspace_digest"),
        "validation_file_sha256": result.get("validation_file_sha256"),
        "summary": title,
        "specialist_target_id": str(target_id),
        "error": result.get("error"),
        "evidence": result.get("evidence"),
    }


def _run_continuous_improvement_cycle(request: dict, mission: dict) -> dict:
    """After the 21 specialist DAG is complete, run one verified improvement cycle per poll."""
    state = _load_continuous_state(mission["id"])
    cycle_id = state.get("current_cycle_id")
    last_completed = state.get("last_cycle_completed_at_ms", 0)
    if (not cycle_id and isinstance(last_completed, int) and last_completed > 0
            and int(time.time() * 1000) - last_completed < MIN_CONTINUOUS_CYCLE_INTERVAL_MS):
        return {
            "ok": True, "operation": "start_or_resume_mission", "mission_id": mission["id"],
            "status": "paused", "completed_in_batch": 0,
            "next_task": {"id": "continuous_improvement_cycle",
                          "title": "Continue the next scheduled quality-improvement cycle."},
            "next_cycle_at_ms": last_completed + MIN_CONTINUOUS_CYCLE_INTERVAL_MS,
            "evidence": "The standing mission remains active. The next maintenance cycle is deferred by the configured 30-minute resource interval; no model call or code change was made.",
        }
    if cycle_id:
        cycle_path = MISSION_LEDGER_ROOT / (cycle_id + ".json")
        if cycle_path.exists():
            cycle_record = _LEDGER.load_mission(cycle_id, MISSION_LEDGER_ROOT)
            cycle_task = next((item for item in cycle_record["tasks"] if item["id"] == "implement"), None)
            if cycle_task and cycle_task["status"] == "completed":
                state["cycle_count"] += 1
                state["last_cycle_completed_at_ms"] = cycle_task.get("updated_at_ms") or int(time.time() * 1000)
                checkpoint = cycle_task.get("checkpoint") or {}
                if checkpoint.get("phase") == "committed_and_validated":
                    state["improvement_count"] += 1
                evidence = cycle_task.get("evidence") or []
                completed_revision = checkpoint.get("revision") or checkpoint.get("base_revision") or (
                    (evidence[-1].get("revision") or evidence[-1].get("base_revision"))
                    if evidence and isinstance(evidence[-1], dict) else None
                )
                if isinstance(completed_revision, str) and re.fullmatch(r"[0-9a-f]{40}", completed_revision):
                    state["latest_revision"] = completed_revision
                state["current_cycle_id"] = None
                state.pop("current_cycle_evaluation", None)
                state.pop("current_cycle_evaluation_id", None)
                cycle_id = None
            elif cycle_task and cycle_task["status"] == "failed" and cycle_task["attempts"] >= 3:
                return {
                    "ok": False, "operation": "start_or_resume_mission", "mission_id": mission["id"],
                    "status": "blocked", "error": "A continuous-improvement cycle exhausted its three durable attempts.",
                    "next_task": {"id": "continuous_improvement_cycle", "title": "Review the failed improvement cycle before resuming."},
                }
    if not cycle_id:
        cycle_id = mission["id"][:42] + "-c" + str(state["cycle_count"] + 1)
        state["current_cycle_id"] = cycle_id
    if not state.get("latest_revision"):
        root_workspace = workspace_for(mission)
        if not root_workspace.is_dir():
            raise WorkspaceError("Completed specialist mission has no retained engineering worktree.")
        state["latest_revision"] = git(root_workspace, "rev-parse", "HEAD")
    maintenance_base = state["latest_revision"]
    if not isinstance(maintenance_base, str) or not re.fullmatch(r"[0-9a-f]{40}", maintenance_base):
        raise WorkspaceError("Continuous-improvement base revision is invalid.")
    root_record = _LEDGER.load_mission(mission["id"], MISSION_LEDGER_ROOT)
    # A failed cycle is retried under the same durable mission ID. Its goal is
    # immutable: changing the evaluator decision mid-retry would make ledger_start
    # reject the existing mission as a different goal and strand the repair.
    if (state.get("current_cycle_evaluation_id") == cycle_id
            and isinstance(state.get("current_cycle_evaluation"), dict)):
        decision = state["current_cycle_evaluation"]
    else:
        decision = _EVALUATOR.evaluate_and_decide(root_record, state)
        state["current_cycle_evaluation"] = decision
        state["current_cycle_evaluation_id"] = cycle_id
    state["last_evaluation"] = decision
    _save_continuous_state(mission["id"], state)
    cycle_mission = dict(
        mission,
        id=cycle_id,
        goal=decision["objective"],
        evaluation_decision=decision,
    )
    # Persist the evaluator's capability gap before dispatching the existing
    # isolated specialist/self-improvement executor. Real independent trust
    # verifiers are wired when provisioned; absent authorities block only
    # capability promotion, never the already-authorized improvement cycle.
    capability_growth, capability_trust_status = _build_capability_growth_engine()
    result = _ORCHESTRATOR.execute_evaluated_cycle(
        decision,
        capability_growth,
        lambda: _execute_evaluated_specialist_cycle(
            {"base_revision": maintenance_base}, mission, root_record,
            decision, cycle_id, maintenance_base,
        ),
    )
    result["capability_trust_provider_status"] = capability_trust_status
    if result.get("ok") and result.get("status") in ("completed", "no_change"):
        completed_revision = result.get("revision") or maintenance_base
        if isinstance(completed_revision, str) and re.fullmatch(r"[0-9a-f]{40}", completed_revision):
            state["latest_revision"] = completed_revision
        changed_files = result.get("changed_files")
        verified_improvement = (
            result.get("status") == "completed"
            and isinstance(changed_files, list) and len(changed_files) > 0
            and isinstance(completed_revision, str)
            and re.fullmatch(r"[0-9a-f]{40}", completed_revision)
            and completed_revision != maintenance_base
        )
        state["cycle_count"] += 1
        if verified_improvement:
            state["improvement_count"] += 1
        history = state.get("cycle_history", [])
        if not isinstance(history, list):
            history = []
        history.append({
            "evaluation_id": decision["evaluation_id"],
            "target_id": (decision.get("selected") or {}).get("target_id", decision["decision_type"]),
            "target": (decision.get("selected") or {}).get("target", decision["decision_type"]),
            "outcome": "improved" if verified_improvement else "no_change",
            "revision": completed_revision,
            "changed_files": changed_files if isinstance(changed_files, list) else [],
            "at_ms": int(time.time() * 1000),
        })
        state["cycle_history"] = history[-50:]
        state["current_cycle_id"] = None
        state.pop("current_cycle_evaluation", None)
        state.pop("current_cycle_evaluation_id", None)
        state["last_cycle_completed_at_ms"] = int(time.time() * 1000)
        # Preserve the three-engine hand-off as durable mission evidence instead
        # of dropping it when the executor result is converted into API output.
        state["last_engine_handoffs"] = result.get("engine_handoffs")
        state["last_capability_trust_provider_status"] = capability_trust_status
        _save_continuous_state(mission["id"], state)
        return {
            "ok": True, "operation": "start_or_resume_mission", "mission_id": mission["id"],
            "status": "paused", "completed_in_batch": 1,
            "progress": [{"task_id": "continuous_improvement_cycle",
                          "status": "improved" if verified_improvement else "evaluated_no_change",
                          "revision": result.get("revision"), "changed_files": result.get("changed_files", [])}],
            "next_task": {"id": "continuous_improvement_cycle",
                          "title": "Evaluate and improve the next weakest JARVIS capability."},
            "continuous_cycle": state["cycle_count"],
            "verified_improvement_count": state["improvement_count"],
            "engine_handoffs": result.get("engine_handoffs"),
            "capability_trust_provider_status": capability_trust_status,
            "evaluation": {
                "id": decision["evaluation_id"],
                "decision_type": decision["decision_type"],
                "selected_target": (decision.get("selected") or {}).get("target_id"),
                "rationale": decision["rationale"],
            },
            "evidence": (
                "The 21-specialist roadmap is complete. One bounded improvement was implemented, committed and validated."
                if verified_improvement else
                "The 21-specialist roadmap is complete. One evaluation found no verified code improvement; this is recorded as an evaluation, not an improvement. The standing mission remains active."
            ) + " The next cycle will run after the configured resource interval.",
        }
    # Persist failed attempts as first-class evaluator evidence. Keep the cycle
    # ID and its original decision so the same isolated repair can resume safely.
    cycle_attempt = 1
    cycle_path = MISSION_LEDGER_ROOT / (cycle_id + ".json")
    if cycle_path.exists():
        try:
            failed_record = _LEDGER.load_mission(cycle_id, MISSION_LEDGER_ROOT)
            failed_task = next((item for item in failed_record.get("tasks", [])
                                if item.get("id") == "implement"), None)
            if failed_task and isinstance(failed_task.get("attempts"), int):
                cycle_attempt = max(1, failed_task["attempts"])
        except Exception:
            pass
    history = state.get("cycle_history", [])
    if not isinstance(history, list):
        history = []
    already_recorded = any(
        isinstance(item, dict) and item.get("cycle_id") == cycle_id
        and item.get("attempt") == cycle_attempt for item in history
    )
    if not already_recorded:
        selected = decision.get("selected") or {}
        history.append({
            "cycle_id": cycle_id,
            "attempt": cycle_attempt,
            "evaluation_id": decision["evaluation_id"],
            "target_id": selected.get("target_id", decision["decision_type"]),
            "target": selected.get("target", decision["decision_type"]),
            "outcome": "failed",
            "revision": result.get("revision") or maintenance_base,
            "error": str(result.get("error") or "validation failed")[:500],
            "at_ms": int(time.time() * 1000),
        })
    state["cycle_history"] = history[-50:]
    state["last_cycle_failure_at_ms"] = int(time.time() * 1000)
    state["last_engine_handoffs"] = result.get("engine_handoffs")
    state["last_capability_trust_provider_status"] = capability_trust_status
    _save_continuous_state(mission["id"], state)
    return {
        "ok": False, "operation": "start_or_resume_mission", "mission_id": mission["id"],
        "status": result.get("status", "failed"),
        "error": result.get("error", "Continuous-improvement cycle did not pass validation."),
        "next_task": {"id": "continuous_improvement_cycle", "title": "Diagnose the failed maintenance cycle before continuing."},
        "engine_handoffs": result.get("engine_handoffs"),
        "capability_trust_provider_status": capability_trust_status,
        "evidence": result.get("evidence", ""),
    }


def start_or_resume_mission(request: dict, mission: dict) -> dict:
    """Create the canonical 21-specialist mission once, then advance its DAG forever."""
    ledger_path = MISSION_LEDGER_ROOT / (mission["id"] + ".json")
    if ledger_path.exists():
        record = _LEDGER.load_mission(mission["id"], MISSION_LEDGER_ROOT)
        if record.get("approved_by_user") is not True or record.get("authorization_revoked") is True:
            raise WorkspaceError("Persisted mission is not authorized to continue.")
        if record.get("status") == "completed":
            return _run_continuous_improvement_cycle(request, mission)
    else:
        if mission.get("standing_authorization") is True:
            raise WorkspaceError("A standing mission cannot be resumed before its first approved activation.")
        plan_specialists(request, mission)
    result = run_mission(
        {"base_revision": request.get("base_revision"), "max_tasks": request.get("max_tasks", 2)},
        mission,
    )
    result["operation"] = "start_or_resume_mission"
    result["standing_authorization"] = result.get("status") == "paused"
    result["evidence"] = (
        str(result.get("evidence", ""))
        + " The mission is persisted and may resume automatically on the next Termux agent poll."
    )
    return result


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
    if target.exists():
        if target.is_symlink() or not target.is_dir():
            raise WorkspaceError("Existing mission workspace is not a safe directory.")
        top = git(target, "rev-parse", "--show-toplevel")
        if Path(top).resolve() != target.resolve():
            raise WorkspaceError("Existing mission workspace resolves to a different repository path.")
        if git(target, "branch", "--show-current") != branch:
            raise WorkspaceError("Existing mission workspace branch does not match the mission identity.")
        ancestor = run(["git", "merge-base", "--is-ancestor", base_revision, "HEAD"], target, 30)
        if ancestor.returncode:
            raise WorkspaceError("Existing mission workspace is not based on the approved base revision.")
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


def _hunk_counts_match(header: str, body: list[str]) -> bool:
    """Check whether a unified hunk body satisfies its declared old/new line counts."""
    match = re.match(r"^@@ -\d+(?:,(\d+))? \+\d+(?:,(\d+))? @@", header)
    if not match:
        return False
    expected_old = int(match.group(1) or 1)
    expected_new = int(match.group(2) or 1)
    actual_old = sum(1 for line in body if line.startswith((" ", "-")))
    actual_new = sum(1 for line in body if line.startswith((" ", "+")))
    return actual_old == expected_old and actual_new == expected_new


def normalize_new_file_modes(target: Path, patch: str, mission: dict) -> str:
    """Normalize safe multi-file separators and add Git's required new-file mode header."""
    raw_lines = patch.splitlines()
    lines = []
    current_hunk_header = None
    hunk_body_start = None
    for line in raw_lines:
        candidate = line.lstrip(" \\t")
        if candidate != line and candidate.startswith("diff --git a/") and current_hunk_header:
            body = lines[hunk_body_start:] if hunk_body_start is not None else []
            trimmed_body = list(body)
            # Remove whitespace-only separators only when the declared hunk is
            # already complete without them. A genuine blank context line stays.
            while trimmed_body and not _hunk_counts_match(current_hunk_header, trimmed_body) and not trimmed_body[-1].strip():
                trimmed_body.pop()
            if _hunk_counts_match(current_hunk_header, trimmed_body):
                if hunk_body_start is not None:
                    del lines[hunk_body_start:]
                    lines.extend(trimmed_body)
                line = candidate
        if line.startswith("diff --git "):
            current_hunk_header = None
            hunk_body_start = None
        elif line.startswith("@@"):
            current_hunk_header = line
            hunk_body_start = len(lines) + 1
        lines.append(line)

    # Unified diffs encode blank source lines with a prefix ("+", "-", or space).
    # Bare empty lines between model-generated file blocks are not valid patch
    # content; remove them so Git sees adjacent diff headers without stray lines.
    lines = [line for line in lines if line != ""]
    output = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.startswith("diff --git a/"):
            output.append(line)
            index += 1
            continue
        paths = line[len("diff --git a/"):].split(" b/", 1)
        if len(paths) != 2 or paths[0] != paths[1]:
            return patch
        relative = paths[0]
        if not allowed_path(relative, mission["allowed_paths"]) or PROTECTED.search(relative):
            return patch
        block_end = index + 1
        while block_end < len(lines) and not lines[block_end].startswith("diff --git "):
            block_end += 1
        block = lines[index + 1:block_end]
        source_path = target / relative
        is_new_file = (
            not source_path.exists()
            and "--- /dev/null" in block
            and "+++ b/" + relative in block
        )
        output.append(line)
        if is_new_file:
            if not any(item.startswith("new file mode ") for item in block):
                output.append("new file mode 100644")
            hunk_positions = [i for i, item in enumerate(block) if item.startswith("@@")]
            if len(hunk_positions) == 1:
                hunk_index = hunk_positions[0]
                hunk_header = block[hunk_index]
                header_match = re.match(r"^@@(?: -0,0 \+1(?:,\d+)? @@)?(.*)$", hunk_header)
                hunk_body = block[hunk_index + 1:]
                body_is_additions = all(
                    item.startswith("+") or item.startswith("\\ No newline at end of file")
                    for item in hunk_body
                )
                added_lines = sum(1 for item in hunk_body if item.startswith("+"))
                if header_match and body_is_additions and added_lines:
                    block[hunk_index] = f"@@ -0,0 +1,{added_lines} @@{header_match.group(1)}"
        output.extend(block)
        index = block_end
    return chr(10).join(output) + (chr(10) if output else "")

def normalize_model_patch_headers(target: Path, patch: str, mission: dict) -> str:
    """Repair only unambiguous model diff omissions using the current file as evidence."""
    lines = patch.splitlines()
    output = []
    index = 0
    while index < len(lines):
        line = lines[index]
        if not line.startswith("diff --git a/"):
            output.append(line)
            index += 1
            continue
        paths = line[len("diff --git a/"):].split(" b/", 1)
        if len(paths) != 2 or paths[0] != paths[1]:
            return patch
        relative = paths[0]
        if not allowed_path(relative, mission["allowed_paths"]) or PROTECTED.search(relative):
            return patch
        source_path = target / relative
        resolved = source_path.resolve()
        root = target.resolve()
        if (source_path.is_symlink() or root not in (resolved, *resolved.parents)
                or not source_path.is_file()):
            return patch
        output.append(line)
        index += 1
        if index < len(lines) and lines[index].startswith("index "):
            output.append(lines[index])
            index += 1
        if index < len(lines) and lines[index] == "--- a/" + relative:
            output.append(lines[index])
            index += 1
            if index >= len(lines) or lines[index] != "+++ b/" + relative:
                return patch
            output.append(lines[index])
            index += 1
        else:
            output.extend(("--- a/" + relative, "+++ b/" + relative))

        try:
            current_lines = source_path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            return patch
        delta = 0
        cursor = 0
        while index < len(lines) and not lines[index].startswith("diff --git "):
            header = lines[index]
            if not header.startswith("@@"):
                output.append(header)
                index += 1
                continue
            header_parts = header[3:-3].split(" +", 1) if header.endswith(" @@") else []
            valid_header = (
                len(header_parts) == 2
                and header_parts[0].startswith("-")
                and header_parts[0][1:].split(",", 1)[0].isdigit()
                and header_parts[1].split(",", 1)[0].isdigit()
            )
            if valid_header:
                output.append(header)
                index += 1
                while index < len(lines) and not lines[index].startswith(("@@", "diff --git ")):
                    output.append(lines[index])
                    index += 1
                continue

            index += 1
            body = []
            while index < len(lines) and not lines[index].startswith(("@@", "diff --git ")):
                body.append(lines[index])
                index += 1
            if not body or any(
                item and item[0] not in " +-\\"
                for item in body
            ):
                return patch

            def content_lines(items):
                old = [item[1:] for item in items if item.startswith((" ", "-"))]
                new = [item[1:] for item in items if item.startswith((" ", "+"))]
                return old, new

            old_lines, new_lines = content_lines(body)
            if not old_lines:
                return patch
            matches = [
                position for position in range(cursor, len(current_lines) - len(old_lines) + 1)
                if current_lines[position:position + len(old_lines)] == old_lines
            ]
            if not matches:
                # Some models insert one formatting space after the diff marker.
                # Remove it only if the resulting old hunk matches the source exactly.
                trimmed = [
                    item[0] + item[2:] if len(item) > 1 and item[0] in " +-" and item[1] == " " else item
                    for item in body
                ]
                trimmed_old, trimmed_new = content_lines(trimmed)
                trimmed_matches = [
                    position for position in range(cursor, len(current_lines) - len(trimmed_old) + 1)
                    if trimmed_old and current_lines[position:position + len(trimmed_old)] == trimmed_old
                ]
                if len(trimmed_matches) != 1:
                    return patch
                body, old_lines, new_lines, matches = trimmed, trimmed_old, trimmed_new, trimmed_matches
            if len(matches) != 1:
                return patch
            position = matches[0]
            old_start = position + 1 - delta
            new_start = position + 1
            output.append(
                "@@ -" + str(old_start) + "," + str(len(old_lines))
                + " +" + str(new_start) + "," + str(len(new_lines)) + " @@"
            )
            output.extend(body)
            current_lines[position:position + len(old_lines)] = new_lines
            delta += len(new_lines) - len(old_lines)
            cursor = position + len(new_lines)
    return chr(10).join(output) + (chr(10) if patch.endswith(chr(10)) else "")


def normalize_proposed_patch(target: Path, patch: str, mission: dict) -> str:
    """Apply the exact deterministic diff normalization used by review and apply."""
    newline = chr(10)
    escaped_newline = chr(92) + "n"
    if escaped_newline in patch:
        normalized = []
        cursor = 0
        while True:
            position = patch.find(escaped_newline, cursor)
            if position < 0:
                normalized.append(patch[cursor:])
                break
            slash_start = position
            while slash_start > cursor and patch[slash_start - 1] == chr(92):
                slash_start -= 1
            next_position = position + len(escaped_newline)
            following = patch[next_position:]
            if next_position == len(patch) or following.startswith(
                ("diff --git ", "index ", "new file mode ", "deleted file mode ",
                 "--- ", "+++ ", "@@ ", "@@", " ", "+", "-")
            ):
                normalized.extend((patch[cursor:slash_start], newline))
            else:
                normalized.append(patch[cursor:next_position])
            cursor = next_position
        patch = "".join(normalized)
    patch = normalize_new_file_modes(target, patch, mission)
    patch = normalize_model_patch_headers(target, patch, mission)
    return normalize_patch_file_separators(patch)


def review_patch_before_apply(patch: str, mission: dict) -> dict:
    """Review a proposed patch before it can modify even the isolated worktree.

    This is a deterministic first gate. The post-apply diff review remains in
    place as a second independent check before any validation command runs.
    """
    if not isinstance(patch, str) or not patch.strip():
        raise WorkspaceError("Pre-implementation review requires a non-empty patch.")
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Pre-implementation review requires the isolated mission worktree.")
    patch = normalize_proposed_patch(target, patch, mission)
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".patch", delete=False) as handle:
        handle.write(patch)
        patch_path = Path(handle.name)
    try:
        parsed = run(["git", "apply", "--numstat", "--recount", str(patch_path)], target, 30)
        if parsed.returncode:
            raise WorkspaceError("Pre-implementation review could not parse the proposed patch: " + parsed.stdout[-1200:])
        paths = []
        for line in parsed.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) == 3:
                paths.append(parts[2])
    finally:
        patch_path.unlink(missing_ok=True)
    if not paths or len(set(paths)) != len(paths):
        raise WorkspaceError("Pre-implementation review rejected an empty or ambiguous file list.")
    if len(paths) > mission["max_changed_files"]:
        raise WorkspaceError("Pre-implementation review rejected a patch over the changed-file budget.")
    if any(not allowed_path(path, mission["allowed_paths"]) or PROTECTED.search(path) for path in paths):
        raise WorkspaceError("Pre-implementation review rejected a path outside the approved mission scope.")
    if not _specialist_patch_has_source_and_test(paths):
        raise WorkspaceError("Pre-implementation review requires both production source and automated regression-test changes.")
    findings = _PATCH_REVIEW.review_diff(patch)
    if findings:
        raise WorkspaceError("Pre-implementation review found blocking issues: " +
                             json.dumps(findings, ensure_ascii=False)[:2500])
    return {
        "ok": True,
        "changed_files": sorted(paths),
        "findings": [],
        "evidence": "Proposed diff passed deterministic safety, test-regression, file-scope and source-plus-test checks before application.",
    }


def apply_patch(request: dict, mission: dict) -> dict:
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Mission workspace does not exist; inspect must run first.")
    patch = request.get("patch")
    if not isinstance(patch, str) or not patch.strip() or len(patch.encode()) > 6_000:
        raise WorkspaceError("A non-empty patch up to 6 KiB is required by the authenticated device-queue payload limit.")
    patch = normalize_proposed_patch(target, patch, mission)
    # Parse the patch before applying it; the temporary file is outside the checkout.
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".patch", delete=False) as handle:
        handle.write(patch)
        patch_path = Path(handle.name)
    try:
        parsed = run(["git", "apply", "--numstat", "--recount", str(patch_path)], target, 30)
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
        dry_run = run(["git", "apply", "--check", "--recount", str(patch_path)], target, 30)
        if dry_run.returncode:
            raise WorkspaceError("Patch does not apply cleanly: " + dry_run.stdout[-2000:])
        applied = run(["git", "apply", "--recount", "--whitespace=error", str(patch_path)], target, 30)
        if applied.returncode:
            raise WorkspaceError("Patch application failed: " + applied.stdout[-2000:])
    finally:
        patch_path.unlink(missing_ok=True)
    # Git diff omits newly-created files until they are staged. Include untracked
    # paths so file budgets and scope checks account for every applied patch entry.
    changed = sorted(set(
        git(target, "diff", "--name-only").splitlines()
        + git(target, "ls-files", "--others", "--exclude-standard").splitlines()
    ))
    if len(changed) > mission["max_changed_files"] or any(
        not allowed_path(path, mission["allowed_paths"]) for path in changed
    ):
        git(target, "reset", "--hard", "HEAD")
        # Remove only paths introduced by this patch; the workspace is isolated.
        for path in paths:
            if path in changed:
                run(["git", "clean", "-f", "--", path], target, 30)
        raise WorkspaceError("Post-apply scope or file budget check failed; workspace changes were reverted.")
    return {"ok": True, "operation": "apply", "mission_id": mission["id"],
            "changed_files": len(changed), "paths": changed,
            "revision": git(target, "rev-parse", "HEAD"),
            "evidence": "Patch was parsed, scope-checked, dry-run checked, and applied in the isolated worktree."}


def review_before_tests(target: Path, mission: dict) -> dict:
    """Review the complete isolated diff before any build or test command runs."""
    # Intent-to-add makes newly-created patch files visible to git diff without
    # staging their contents or committing anything.
    git(target, "add", "-N", "--", *mission["allowed_paths"])
    diff = git(target, "diff", "--no-ext-diff", "--unified=0", "HEAD", "--", *mission["allowed_paths"])
    whitespace = run(
        ["git", "diff", "--check", "HEAD", "--", *mission["allowed_paths"]],
        target, 30,
    )
    findings = _PATCH_REVIEW.review_diff(
        diff, "\n".join(part for part in (whitespace.stdout, whitespace.stderr) if part)
    )
    return {
        "ok": not findings,
        "findings": findings,
        "changed_files": sorted(set(
            git(target, "diff", "--name-only", "HEAD", "--", *mission["allowed_paths"]).splitlines()
            + git(target, "ls-files", "--others", "--exclude-standard", "--", *mission["allowed_paths"]).splitlines()
        )),
        "evidence": "Deterministic pre-test review inspected the full scoped diff and whitespace checks.",
    }


_SECURE_VALIDATION_EXECUTOR = None


def configure_secure_validation_executor(executor) -> None:
    """Install the provisioned Firecracker validation adapter at service startup.

    The adapter must call AttemptSupervisor.run(AttemptRequest) and return only
    output released after the supervisor has verified the signed receipt and
    independent teardown attestation. This module deliberately does not build
    host credentials or provide a local fallback.
    """
    global _SECURE_VALIDATION_EXECUTOR
    if executor is not None and not callable(executor):
        raise WorkspaceError("Secure validation executor must be a callable adapter.")
    _SECURE_VALIDATION_EXECUTOR = executor


def configure_firecracker_supervisor(supervisor, request_builder, output_decoder):
    """Wire an already-qualified supervisor into workspace validation.

    This function does not create or qualify a host. The caller must supply a
    provisioned AttemptSupervisor, trusted approval/request builder, and decoder
    for the host's quarantined output format.
    """
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    try:
        from sandbox.firecracker_host.workspace_adapter import SupervisorWorkspaceAdapter
        adapter = SupervisorWorkspaceAdapter(
            supervisor=supervisor,
            request_builder=request_builder,
            output_decoder=output_decoder,
        )
    except Exception as exc:
        raise WorkspaceError("Unable to configure the qualified Firecracker supervisor adapter.") from exc
    configure_secure_validation_executor(adapter)
    return adapter


def _validate_secure_executor_result(result, mission, checks, expected_revision):
    """Reject unbound, incomplete, or unverified guest results before acceptance."""
    if not isinstance(result, dict):
        raise WorkspaceError("Secure executor returned no structured result.")
    if result.get("state") != "verified":
        raise WorkspaceError("Firecracker supervisor did not return a verified attempt.")
    receipt = result.get("receipt")
    if not isinstance(receipt, dict) or not receipt:
        raise WorkspaceError("Verified Firecracker result is missing its signed execution receipt.")
    workspace_digest = result.get("workspace_digest")
    if (not isinstance(workspace_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", workspace_digest)
            or receipt.get("workspace_digest") != workspace_digest):
        raise WorkspaceError("Verified execution receipt is not bound to the exact staged workspace digest.")
    if result.get("mission_id") != mission["id"]:
        raise WorkspaceError("Secure validation result is bound to a different mission.")
    if result.get("base_revision") != expected_revision:
        raise WorkspaceError("Secure validation result is bound to a different base revision.")
    if result.get("checks") != checks:
        raise WorkspaceError("Secure validation result does not cover the exact requested checks.")
    attempt_id = result.get("attempt_id")
    if not isinstance(attempt_id, str) or not MISSION_ID.fullmatch(attempt_id):
        raise WorkspaceError("Secure validation result has no valid attempt identity.")
    approval = mission.get("execution_approval")
    if not isinstance(approval, dict):
        raise WorkspaceError("Receipt-bound workspace manifest has no persisted owner approval context.")
    if approval.get("workspace_digest") != workspace_digest:
        raise WorkspaceError("Verified workspace digest is not bound to the persisted owner execution approval.")
    try:
        from sandbox.firecracker_host.approval import approval_scope_digest
        from sandbox.firecracker_host.protocol import validate_workspace_manifest
        limits = approval.get("resource_limits")
        workspace_manifest = result.get("workspace_manifest")
        validated_manifest = validate_workspace_manifest(
            workspace_manifest,
            expected_attempt_id=attempt_id,
            expected_task_id=approval.get("task_id"),
            expected_approval_scope_digest=approval_scope_digest(approval),
            expected_fencing_token=approval.get("fencing_token"),
            allowed_paths=approval.get("allowed_paths"),
            max_total_bytes=limits.get("disk_bytes") if isinstance(limits, dict) else 0,
        )
    except Exception as exc:
        raise WorkspaceError(
            "Receipt-bound workspace file manifest failed owner-scope or canonical digest verification."
        ) from exc
    if validated_manifest["workspace_digest"] != workspace_digest:
        raise WorkspaceError("Receipt-bound file manifest does not match the signed workspace digest.")
    workspace_file_sha256 = {
        item["path"]: item["sha256"] for item in validated_manifest["files"]
    }
    results = result.get("results")
    if not isinstance(results, list) or not results:
        raise WorkspaceError("Secure validation result contains no test evidence.")
    if any(not isinstance(item, dict) or not isinstance(item.get("output"), str)
           or isinstance(item.get("exit_code"), bool)
           or not isinstance(item.get("exit_code"), int)
           for item in results):
        raise WorkspaceError("Guest validation evidence contains a malformed result entry.")
    expected_profiles = [SECURE_GUEST_PROFILES.get(checks[0])] if len(checks) == 1 else []
    actual_profiles = [item.get("profile") for item in results]
    if (not expected_profiles or actual_profiles != expected_profiles
            or any(item.get("check") != checks[0] for item in results)):
        raise WorkspaceError("Guest evidence does not match the qualified fixed command profile and validation check.")
    if any(item.get("exit_code") != 0 for item in results):
        return {"ok": False, "operation": "validate", "mission_id": mission["id"],
                "attempt_id": attempt_id, "workspace_digest": workspace_digest,
                "results": results, "receipt": receipt,
                "evidence": "The independently verified guest completed, but one or more validation checks failed."}
    revision = result.get("revision")
    if revision != expected_revision or not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise WorkspaceError("Guest validation evidence is not bound to the approved source revision.")
    try:
        receipt_bytes = json.dumps(
            receipt, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise WorkspaceError("Supervisor receipt is not canonical JSON evidence.") from exc
    if not receipt_bytes or len(receipt_bytes) > 65536:
        raise WorkspaceError("Supervisor receipt exceeds the bounded evidence size.")
    return {"ok": True, "operation": "validate", "mission_id": mission["id"],
            "attempt_id": attempt_id, "revision": revision,
            "workspace_digest": workspace_digest, "results": results,
            "workspace_file_sha256": workspace_file_sha256,
            "receipt_sha256": hashlib.sha256(receipt_bytes).hexdigest(),
            "evidence": "Fixed validation commands passed inside the independently attested Firecracker guest; AttemptSupervisor verified the signed receipt, exact staged file manifest and independent teardown proof."}


def attach_execution_approval_operation(request: dict, mission: dict) -> dict:
    """Persist a fresh owner-signed per-attempt grant before a specialist task runs."""
    approval = request.get("execution_approval")
    expected_revision = request.get("expected_mission_revision")
    if not isinstance(approval, dict):
        raise WorkspaceError("An owner-signed execution_approval object is required.")
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 1:
        raise WorkspaceError("A positive expected_mission_revision is required.")
    attached = attach_execution_approval(
        mission["id"], approval, expected_revision=expected_revision
    )
    return {
        "ok": True,
        "operation": "attach_execution_approval",
        "mission_id": mission["id"],
        "mission_revision": attached["revision"],
        "attempt_id": approval["attempt_id"],
        "expires_at_ms": approval["expires_at_ms"],
        "evidence": "The short-lived owner-signed grant was structurally checked and persisted. The dedicated host must still verify its signature and exact workspace digest before execution.",
    }


def attach_execution_approval(mission_id: str, approval: dict, *, expected_revision: int) -> dict:
    """Persist an owner-signed per-attempt grant; host verification remains mandatory."""
    try:
        return _LEDGER.attach_execution_approval(
            mission_id, approval, expected_revision=expected_revision, root=MISSION_LEDGER_ROOT
        )
    except Exception as exc:
        raise WorkspaceError("Unable to attach owner execution approval: " + str(exc)[:300]) from exc


def validate(request: dict, mission: dict, *, _allow_local_execution_for_test: bool = False) -> dict:
    """Validate in the qualified guest only; local execution is test-fixture-only.

    Model-generated source and dependency code must never run in the Android,
    Termux, Worker, or ordinary host process. Until the dedicated Firecracker
    supervisor is provisioned and wired, validation fails closed. The private
    test-only override exists solely for controlled stub-executable unit tests.
    """
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Mission workspace does not exist.")
    checks = request.get("checks")
    if (not isinstance(checks, list) or not checks or len(set(checks)) != len(checks)
            or any(c not in CHECKS for c in checks)):
        raise WorkspaceError("Validation checks must be unique entries from the fixed allowlist: " + ", ".join(CHECKS))
    if _allow_local_execution_for_test is not True:
        executor = _SECURE_VALIDATION_EXECUTOR
        if executor is None:
            return {
                "ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                "results": [],
                "error": (
                    "Secure Firecracker execution is not provisioned. Refusing to run repository "
                    "tests, build scripts, package tools, or model-generated code as local subprocesses."
                ),
                "evidence": "Fail-closed: no local command was launched; secure guest execution remains unavailable.",
            }
        # One owner-approved fixed profile is executed per attempt. Worker and
        # Android checks remain blocked until their immutable guest runtimes and
        # independent qualification suites exist.
        unsupported = [check for check in checks if check not in SECURE_GUEST_PROFILES]
        if len(checks) != 1 or unsupported:
            return {"ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                    "results": [], "error": "Qualified guest profiles are not yet available for: " + ", ".join(unsupported),
                    "evidence": "No guest or local command was launched for unsupported validation profiles."}
        try:
            persisted_mission = _LEDGER.load_mission(mission["id"], root=MISSION_LEDGER_ROOT)
            execution_approval = persisted_mission.get("execution_approval")
            persisted_tasks = persisted_mission.get("tasks")
        except Exception:
            execution_approval = None
            persisted_tasks = None
        if not isinstance(execution_approval, dict):
            return {
                "ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                "results": [],
                "error": "A fresh owner-signed execution approval is required for this exact workspace snapshot.",
                "evidence": "Fail-closed: no supervisor request or local command was created without a persisted owner grant.",
            }
        if execution_approval.get("mission_id") != mission["id"]:
            return {
                "ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                "results": [],
                "error": "The persisted owner approval is bound to a different mission.",
                "evidence": "Fail-closed: no supervisor request or local command was created for a cross-mission grant.",
            }
        task_ids = {
            task.get("id") for task in persisted_tasks if isinstance(task, dict)
        } if isinstance(persisted_tasks, list) else set()
        if execution_approval.get("task_id") not in task_ids:
            return {
                "ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                "results": [],
                "error": "The persisted owner approval does not target a task in this mission.",
                "evidence": "Fail-closed: no supervisor request or local command was created for an unbound task grant.",
            }
        expected_profile = SECURE_GUEST_PROFILES[checks[0]]
        if execution_approval.get("command_profile") != expected_profile:
            return {"ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                    "results": [], "error": "Owner approval command profile does not match the requested validation check.",
                    "evidence": "Fail-closed: no guest request or local command was launched for a profile mismatch."}
        base_revision = git(target, "rev-parse", "HEAD")
        secure_mission = dict(mission)
        secure_mission["tasks"] = persisted_tasks
        secure_mission["execution_approval"] = execution_approval
        try:
            guest_result = executor(target=target, mission=secure_mission, checks=list(checks),
                                    profiles=[expected_profile], base_revision=base_revision)
        except Exception as exc:
            return {"ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                    "results": [], "error": "Secure Firecracker attempt failed: " + str(exc)[:500],
                    "evidence": "No local fallback was attempted after secure executor failure."}
        try:
            return _validate_secure_executor_result(guest_result, secure_mission, checks, base_revision)
        except WorkspaceError as exc:
            return {"ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
                    "results": [], "error": str(exc),
                    "evidence": "Guest output was rejected; no local fallback or success state was recorded."}
    if any(check in ANDROID_VALIDATION_CHECKS for check in checks) and not android_sdk_configured():
        return {
            "ok": False, "blocked": True, "operation": "validate", "mission_id": mission["id"],
            "results": [],
            "error": (
                "Android project files changed, but this environment has no configured Android SDK. "
                "The task is blocked and cannot be marked complete without Android unit tests and a build."
            ),
            "evidence": "Fail-closed: Android validation was not available; no success was recorded.",
        }
    deadline = time.monotonic() + mission["max_build_minutes"] * 60
    results = []
    worker_dir = target / "worker"
    worker_package = worker_dir / "package.json"
    worker_modules = worker_dir / "node_modules"
    if worker_dir.is_symlink() or worker_package.is_symlink():
        raise WorkspaceError("Worker package paths must not be symbolic links.")
    if "worker_tests" in checks and worker_package.is_file():
        if worker_modules.is_symlink():
            raise WorkspaceError("Worker node_modules must not be a symbolic link.")
        package_changed = bool(
            git(target, "diff", "--name-only", "HEAD", "--", "worker/package.json", "worker/package-lock.json")
            or git(target, "ls-files", "--others", "--exclude-standard", "--", "worker/package.json", "worker/package-lock.json")
        )
        if not worker_modules.is_dir() or package_changed:
            remaining = int(deadline - time.monotonic())
            if remaining <= 0:
                raise WorkspaceError("Mission build-time budget exhausted before Worker dependency setup.")
            install_command = [
                "npm", "--prefix", "worker", "install", "--no-package-lock",
                "--no-audit", "--no-fund", "--ignore-scripts",
            ]
            install = run(install_command, target, min(remaining, 900))
            results.append({
                "check": "worker_install", "command": " ".join(install_command),
                "exit_code": install.returncode, "output": install.stdout[-6000:],
            })
            if install.returncode:
                return {
                    "ok": False, "operation": "validate", "mission_id": mission["id"],
                    "results": results,
                    "evidence": "Worker dependency installation failed; no test or success state was reported.",
                }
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
    # The private test-only local runner exposes hashes so orchestration fixtures
    # exercise the same exact-byte packaging contract as the qualified guest path.
    test_changed = sorted(set(
        git(target, "diff", "--name-only", "HEAD").splitlines()
        + git(target, "ls-files", "--others", "--exclude-standard").splitlines()
    ))
    test_file_sha256 = {}
    root = target.resolve(strict=True)
    for relative in test_changed:
        path = target / relative
        if path.is_symlink() or not path.is_file():
            raise WorkspaceError("Test-only validation cannot hash a non-regular changed file.")
        try:
            resolved = path.resolve(strict=True)
            resolved.relative_to(root)
        except (OSError, ValueError) as exc:
            raise WorkspaceError("Test-only validation file escaped its workspace.") from exc
        test_file_sha256[relative] = hashlib.sha256(resolved.read_bytes()).hexdigest()
    return {"ok": True, "operation": "validate", "mission_id": mission["id"],
            "revision": git(target, "rev-parse", "HEAD"), "results": results,
            "workspace_file_sha256": test_file_sha256,
            "evidence": "Every requested allowlisted validation command exited successfully."}


def redact_model_context(value):
    value = re.sub(r"(?i)(bearer\s+)[A-Za-z0-9._~+/-]{20,}", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)((?:api[_-]?key|token|password|secret)\s*[:=]\s*)['\"]?[^'\"\s,;]{8,}", r"\1[REDACTED]", value)
    value = re.sub(r"(?i)AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9]{20,}", "[REDACTED_CREDENTIAL]", value)
    return value


def _mission_topic_terms(mission):
    """Extract bounded, non-generic terms from the approved improvement objective."""
    goal = str(mission.get("goal") or "").lower()
    ignored = {
        "jarvis", "improve", "improvement", "capability", "capabilities",
        "system", "yourself", "immediately", "this", "that", "with", "from",
        "into", "make", "more", "better", "work", "topic", "implement",
    }
    terms = []
    for term in re.findall(r"[a-z0-9_]{3,}", goal):
        if term not in ignored and term not in terms:
            terms.append(term)
        if len(terms) == 16:
            break
    return terms


def model_context(target, mission, extra=""):
    files = []
    topic_terms = _mission_topic_terms(mission)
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
        # Static architecture priorities are useful for broad missions, but a
        # topic-directed mission must inspect the actual implementation and tests
        # for that topic before generic high-scoring files.
        path_text = relative.lower().replace("_", " ").replace("-", " ")
        source_text = source.lower()
        path_hits = sum(1 for term in topic_terms if term in path_text)
        source_hits = sum(1 for term in topic_terms if re.search(r"\b" + re.escape(term) + r"\b", source_text))
        score += path_hits * 12 + source_hits * 3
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
    topic_header = ("Mission focus: " + ", ".join(topic_terms) + "\n"
                    if topic_terms else "Mission focus: broad JARVIS-wide improvement\n")
    return ("Base: " + git(target, "rev-parse", "HEAD") + "\n" + topic_header
            + "Approved tracked paths:\n" + tree[:1800]
            + "\nStatus:\n" + git(target, "status", "--short")[:500] + "\n"
            + "\n".join(chunks) + "\n" + extra[:3500])[:11800]


def ask_model(prompt, context):
    base = os.environ.get("JARVIS_AI_GATEWAY_URL", "").strip().rstrip("/")
    if not base.startswith("https://"): raise WorkspaceError("A configured HTTPS staging AI gateway is required.")
    device_id = os.environ.get("JARVIS_CI_DEVICE_ID", "").strip()
    private_pem = os.environ.get("JARVIS_CI_PRIVATE_KEY_PEM", "")
    if not device_id or not private_pem:
        raise WorkspaceError("A paired CI device ID and P-256 private key are required for signed gateway access.")
    try:
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        private_key = serialization.load_pem_private_key(private_pem.encode("utf-8"), password=None)
        if not isinstance(private_key, ec.EllipticCurvePrivateKey) or private_key.curve.name != "secp256r1":
            raise ValueError("CI gateway key must be a P-256 EC private key")
    except Exception as exc:
        raise WorkspaceError("CI gateway signing key is invalid: " + str(exc)[:200]) from exc
    endpoint = base if base.endswith("/v1/chat") else base + "/v1/chat"
    path = "/v1/chat"
    body = json.dumps({
        "message": prompt[:5800],
        "history": context[:11800],
        "outputFormat": "jarvis_patch_v1",
    }, separators=(",", ":")).encode()
    body_hash = hashlib.sha256(body).hexdigest()
    data = None
    for attempt in range(5):
        # Every attempt gets a fresh nonce and signature. A previous request may
        # have reached the Worker even when its response was lost; replaying the
        # same signed nonce would then be correctly rejected by the gateway.
        timestamp = str(int(time.time() * 1000))
        nonce = base64.urlsafe_b64encode(os.urandom(24)).rstrip(b"=").decode("ascii")
        canonical = ".".join((timestamp, nonce, "POST", path, body_hash)).encode("utf-8")
        signature = private_key.sign(canonical, ec.ECDSA(hashes.SHA256()))
        req = urllib.request.Request(
            endpoint, data=body,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json",
                "User-Agent": "JARVIS-Android/3.0 (+https://github.com/Manekdm13/Jarvis-ai-android-)",
                "X-Jarvis-Device-Id": device_id,
                "X-Jarvis-Timestamp": timestamp,
                "X-Jarvis-Nonce": nonce,
                "X-Jarvis-Signature": base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii"),
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=150) as response:
                raw_response = response.read(24_001)
                if len(raw_response) > 24_000:
                    raise WorkspaceError("AI gateway response exceeds the 24 KiB response limit.")
                data = json.loads(raw_response.decode("utf-8", errors="replace"))
            break
        except urllib.error.HTTPError as exc:
            if exc.code not in (408, 425, 429, 500, 502, 503, 504) or attempt == 4:
                detail = ""
                try: detail = exc.read(1000).decode("utf-8", errors="replace")
                except Exception: pass
                raise WorkspaceError("AI gateway HTTP " + str(exc.code) + ": " + redact_model_context(detail)[:500])
            time.sleep(min(2 ** (attempt + 1), 16))
        except urllib.error.URLError as exc:
            reason = exc.reason
            retryable = isinstance(reason, (socket.gaierror, TimeoutError, socket.timeout,
                                            ConnectionResetError, ConnectionAbortedError,
                                            BrokenPipeError, ssl.SSLEOFError))
            if isinstance(reason, ssl.SSLError):
                retryable = "unexpected eof" in str(reason).lower() or "eof occurred" in str(reason).lower()
            if not retryable or attempt == 4:
                raise WorkspaceError("AI gateway request failed: " + str(exc)[:400])
            time.sleep(min(2 ** (attempt + 1), 16))
        except (TimeoutError, socket.timeout, ConnectionResetError, ConnectionAbortedError,
                BrokenPipeError, ssl.SSLError) as exc:
            retryable = not isinstance(exc, ssl.SSLError) or "eof" in str(exc).lower()
            if not retryable or attempt == 4:
                raise WorkspaceError("AI gateway request failed: " + str(exc)[:400])
            time.sleep(min(2 ** (attempt + 1), 16))
    if data is None:
        raise WorkspaceError("AI gateway did not return a response after bounded retries.")
    reply = data.get("reply") if isinstance(data, dict) else None
    if not isinstance(reply, str) or not reply.strip(): raise WorkspaceError("AI provider returned no patch proposal.")
    return reply.strip()


def _extract_ai_json_object(reply):
    """Accept strict JSON or one JSON object wrapped in a model markdown fence."""
    if not isinstance(reply, str):
        raise WorkspaceError("AI response must be text containing a JSON object.")
    try:
        response_size = len(reply.encode("utf-8"))
    except UnicodeEncodeError as exc:
        raise WorkspaceError("AI response is not valid UTF-8 text.") from exc
    if response_size > 24_000:
        raise WorkspaceError("AI response exceeds the 24 KiB response limit.")
    candidate = reply.strip()
    if candidate.startswith("```"):
        candidate = re.sub(r"^\`\`\`(?:json)?\s*", "", candidate, count=1, flags=re.IGNORECASE)
        candidate = re.sub(r"\s*\`\`\`$", "", candidate, count=1)
    try:
        return json.loads(candidate)
    except json.JSONDecodeError:
        # Some providers prepend a short sentence despite the JSON-only contract.
        # Extract exactly one balanced object; json.loads still validates all syntax.
        start = candidate.find("{")
        if start < 0:
            raise WorkspaceError("AI response was not valid JSON containing summary and patch fields.")
        depth, quoted, escaped = 0, False, False
        for index in range(start, len(candidate)):
            char = candidate[index]
            if quoted:
                if escaped:
                    escaped = False
                elif char == "\\":
                    escaped = True
                elif char == '"':
                    quoted = False
                continue
            if char == '"':
                quoted = True
            elif char == "{":
                depth += 1
            elif char == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(candidate[start:index + 1])
                    except json.JSONDecodeError as exc:
                        raise WorkspaceError("AI response contained a malformed JSON object: " + str(exc)) from exc
        raise WorkspaceError("AI response did not contain a complete JSON object.")


def parse_ai_patch(reply):
    if not isinstance(reply, str):
        raise WorkspaceError("AI response must be text.")
    # Bound the complete provider response before scanning or extracting JSON;
    # checking only the extracted patch would allow oversized wrapper/preamble data.
    if len(reply.encode("utf-8")) > 24 * 1024:
        raise WorkspaceError("AI response exceeded the 24 KiB response limit.")
    data = _extract_ai_json_object(reply)
    if not isinstance(data, dict):
        raise WorkspaceError("AI response must be a JSON object containing summary and patch fields.")
    summary_value = data.get("summary")
    patch = data.get("patch")
    if not isinstance(summary_value, str) or not isinstance(patch, str):
        raise WorkspaceError("AI response must contain string summary and patch fields.")
    summary = summary_value.strip()[:500] or "AI-generated improvement"
    if not patch.strip():
        # An intentional no-op is distinct from malformed or incomplete model output.
        return summary, ""
    if "diff --git " in patch and not patch.startswith("diff --git "):
        patch = patch[patch.index("diff --git "):].strip()
    if not patch.startswith("diff --git ") or len(patch.encode()) > 6000:
        raise WorkspaceError("AI did not return a valid unified Git patch within 6 KiB.")
    return summary, patch


def commit_isolated_changes(target, mission, summary, expected_file_sha256):
    """Commit only the immutable Git tree whose blobs match the verified guest manifest."""
    if not isinstance(expected_file_sha256, dict) or not expected_file_sha256:
        raise WorkspaceError("Verified workspace file hashes are required before committing.")

    env = _safe_subprocess_environment()

    def raw_git(*args, input_bytes=None, timeout=30):
        try:
            completed = subprocess.run(
                ["git", *args], cwd=target, env=env, input=input_bytes,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                timeout=timeout, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise WorkspaceError("Could not inspect the exact validated Git tree.") from exc
        if completed.returncode:
            output = completed.stdout.decode("utf-8", errors="replace") if completed.stdout else ""
            raise WorkspaceError("Git snapshot operation failed: " + output[-1200:])
        return completed.stdout

    def nul_paths(raw):
        try:
            return [item.decode("utf-8", errors="strict")
                    for item in raw.split(bytes([0])) if item]
        except UnicodeError as exc:
            raise WorkspaceError("Changed workspace paths are not valid UTF-8.") from exc

    # Include staged, unstaged and untracked paths. Never stage the entire
    # allowlist: only the files validated for this exact attempt may enter.
    tracked_changes = nul_paths(raw_git("diff", "--name-only", "-z", "HEAD"))
    untracked_changes = nul_paths(raw_git("ls-files", "--others", "--exclude-standard", "-z"))
    changed = sorted(set(tracked_changes + untracked_changes))
    if not changed:
        raise WorkspaceError("No isolated changes exist to commit.")
    if len(changed) > mission.get("max_changed_files", 500):
        raise WorkspaceError("Validated changes exceed the approved mission file budget.")

    for relative in changed:
        if (not relative or relative.startswith("/") or chr(92) in relative
                or any(part in ("", ".", "..") for part in relative.split("/"))
                or Path(relative).as_posix() != relative
                or not allowed_path(relative, mission["allowed_paths"])
                or PROTECTED.search(relative)):
            raise WorkspaceError("Refusing to commit a non-canonical or out-of-scope workspace path.")
        digest = expected_file_sha256.get(relative)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise WorkspaceError("Verified workspace manifest omitted a valid hash for " + relative + ".")

    parent = git(target, "rev-parse", "HEAD")
    branch_ref = git(target, "symbolic-ref", "--quiet", "HEAD")
    expected_ref = "refs/heads/jarvis/self-improve/" + mission["id"]
    if branch_ref != expected_ref:
        raise WorkspaceError("Isolated worktree is not on the expected mission branch.")

    git(target, "add", "--", *changed)
    tree_sha = git(target, "write-tree")
    if not re.fullmatch(r"[0-9a-f]{40}", tree_sha):
        raise WorkspaceError("Git did not return a valid immutable tree identity.")

    # Validate the staged tree objects, not the mutable working-tree paths.
    tree_entries = {}
    for entry in raw_git("ls-tree", "-r", "-z", tree_sha).split(bytes([0])):
        if not entry:
            continue
        try:
            metadata, raw_path = entry.split(bytes([9]), 1)
            mode, object_type, object_id = metadata.decode("ascii").split(" ", 2)
            relative = raw_path.decode("utf-8", errors="strict")
        except (ValueError, UnicodeError) as exc:
            raise WorkspaceError("Staged Git tree contains a malformed entry.") from exc
        tree_entries[relative] = (mode, object_type, object_id)

    for relative in changed:
        entry = tree_entries.get(relative)
        if entry is None:
            raise WorkspaceError("Validated manifest does not authorize deleting " + relative + ".")
        mode, object_type, object_id = entry
        if mode not in ("100644", "100755") or object_type != "blob":
            raise WorkspaceError("Refusing to commit a non-regular staged file: " + relative + ".")
        actual_digest = hashlib.sha256(raw_git("cat-file", "blob", object_id, timeout=60)).hexdigest()
        if actual_digest != expected_file_sha256[relative]:
            raise WorkspaceError(
                "Staged Git blob differs from the guest-validated file hash: " + relative + "."
            )

    # Commit the verified tree object directly. A subsequent worktree/index race
    # cannot change this immutable tree; update-ref's old-value check prevents a
    # concurrent branch advance from being overwritten.
    author_name = "JARVIS Self-Improvement"
    env["GIT_AUTHOR_NAME"] = author_name
    env["GIT_AUTHOR_EMAIL"] = "jarvis-self-improvement@local.invalid"
    env["GIT_COMMITTER_NAME"] = author_name
    env["GIT_COMMITTER_EMAIL"] = env["GIT_AUTHOR_EMAIL"]
    message = "JARVIS self-improvement: " + re.sub(r"\s+", " ", summary).strip()[:100]
    commit_output = raw_git(
        "-c", "core.hooksPath=" + os.devnull,
        "-c", "commit.gpgsign=false",
        "commit-tree", tree_sha, "-p", parent, "-m", message, timeout=30,
    )
    try:
        revision = commit_output.decode("ascii", errors="strict").strip()
    except UnicodeError as exc:
        raise WorkspaceError("Git returned an invalid commit identity.") from exc
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise WorkspaceError("Git did not return a valid commit identity.")

    # Compare-and-swap: do not overwrite a concurrent update to the mission ref.
    git(target, "update-ref", branch_ref, revision, parent)
    if git(target, "rev-parse", "HEAD") != revision:
        raise WorkspaceError("Mission branch did not advance to the validated commit.")
    if raw_git("status", "--porcelain", "--untracked-files=all"):
        raise WorkspaceError(
            "Workspace changed after the validated commit snapshot; mission remains blocked."
        )
    return changed, revision

def autonomous_improve(request, mission):
    base = request.get("base_revision")
    if not isinstance(base, str): raise WorkspaceError("Verified base_revision is required.")
    target, branch = ensure_worktree(mission, base)
    ledger_start(mission, base, branch)
    deadline = time.monotonic() + mission["max_build_minutes"] * 60
    goal = str(mission.get("goal") or "Find and implement the highest-value safe JARVIS improvement.")
    checks = BASE_VALIDATION_CHECKS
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
            "No arbitrary shell commands, destructive actions or data exfiltration. If repairing a failed attempt, correct every reported patch-format or validation error. "
            "Every implementation change must include a relevant automated regression-test change; source-only patches are rejected. "
            "For EVERY changed file, emit a complete Git unified diff with all mandatory headers in this exact order: "
            "'diff --git a/PATH b/PATH', '--- a/PATH' (or '--- /dev/null' for a new file), "
            "'+++ b/PATH', then one or more valid hunks. Never omit the --- or +++ file headers. "
            "Every hunk header MUST contain valid old/new line ranges, for example '@@ -1,1 +1,1 @@'; a bare '@@' is invalid. "
            "Do not put literal backslash-n characters between diff lines. Use actual newline separators. "
            "Example for changing answer = 1 to answer = 42: "
            "'diff --git a/worker/src/answer.py b/worker/src/answer.py\\n--- a/worker/src/answer.py\\n+++ b/worker/src/answer.py\\n@@ -1 +1 @@\\n-answer = 1\\n+answer = 42\\n'. "
            "Return ONLY valid JSON with string summary and string patch keys. An intentional no-op must be valid JSON with patch set to an empty string. "
            "Patch must begin 'diff --git ', be <=6000 UTF-8 bytes and touch <="
            + str(mission["max_changed_files"]) + " files. If no safe improvement exists, return an empty patch."
        )
        try:
            summary, patch = parse_ai_patch(ask_model(prompt, context))
        except WorkspaceError as exc:
            failure = "AI patch response was rejected: " + str(exc)
            attempts.append({"attempt": number, "summary": "Rejected AI patch response",
                             "changed_files": [], "validation_ok": False,
                             "validation": [], "patch_error": str(exc)})
            ledger_checkpoint(
                mission["id"],
                {"phase": "patch_rejected", "attempt": number,
                 "workspace_revision": git(target, "rev-parse", "HEAD")},
                {"passed": False, "attempt": number, "patch_error": str(exc)},
            )
            continue
        if not patch:
            if failure:
                # An empty response after a failed validation is a failed repair,
                # never a successful no-op. Preserve the failed workspace for diagnosis.
                ledger_finish(
                    mission["id"], "failed",
                    {"phase": "repair_returned_no_patch", "base_revision": base,
                     "workspace_revision": git(target, "rev-parse", "HEAD")},
                    {"passed": False, "reason": "AI returned no repair patch after validation failure",
                     "attempts": attempts, "failure": failure[:2000]},
                )
                return {"ok": False, "operation": "autonomous", "status": "failed",
                        "mission_id": mission["id"], "workspace": str(target), "branch": branch,
                        "base_revision": base, "revision": git(target, "rev-parse", "HEAD"),
                        "summary": summary, "changed_files": sorted(set(
                            git(target, "diff", "--name-only").splitlines()
                            + git(target, "ls-files", "--others", "--exclude-standard").splitlines()
                        )), "attempts": attempts,
                        "error": "AI returned no repair patch after validation failed; the mission remains failed for review.",
                        "evidence": "No success was recorded. Failed isolated changes were retained for diagnosis."}
            ledger_finish(mission["id"], "completed",
                          {"phase": "no_change", "base_revision": base},
                          {"passed": True, "reason": "model found no safe evidence-backed change"})
            return {"ok": True, "operation": "autonomous", "status": "no_change",
                    "mission_id": mission["id"], "workspace": str(target), "branch": branch,
                    "base_revision": base, "revision": base, "summary": summary,
                    "changed_files": [], "attempts": attempts,
                    "evidence": "The AI found no safe, evidence-backed change for this mission. No files were modified."}
        try:
            pre_implementation_review = review_patch_before_apply(patch, mission)
        except WorkspaceError as exc:
            failure = (
                "Pre-implementation review rejected patch: " + str(exc)
                + "\\nRejected patch excerpt (repair this exact diff; do not repeat it):\\n"
                + patch[:2200]
            )
            attempts.append({"attempt": number, "summary": summary,
                             "changed_files": [], "validation_ok": False,
                             "pre_implementation_review": {"ok": False, "error": str(exc)},
                             "validation": []})
            ledger_checkpoint(
                mission["id"],
                {"phase": "pre_implementation_review_rejected", "attempt": number,
                 "workspace_revision": git(target, "rev-parse", "HEAD")},
                {"passed": False, "pre_implementation_review_error": str(exc)},
            )
            continue
        ledger_checkpoint(
            mission["id"],
            {"phase": "pre_implementation_review_passed", "attempt": number,
             "changed_files": pre_implementation_review["changed_files"],
             "review": pre_implementation_review,
             "workspace_revision": git(target, "rev-parse", "HEAD")},
        )
        try:
            applied = apply_patch({"patch": patch}, mission)
        except WorkspaceError as exc:
            failure = (
                "Patch application failed: " + str(exc)
                + "\\nRejected patch excerpt (repair this exact diff; do not repeat it):\\n"
                + patch[:2200]
            )
            attempts.append({"attempt": number, "summary": summary,
                             "changed_files": [], "validation_ok": False,
                             "validation": [], "patch_error": str(exc)})
            ledger_checkpoint(
                mission["id"],
                {"phase": "patch_rejected", "attempt": number,
                 "workspace_revision": git(target, "rev-parse", "HEAD")},
                {"passed": False, "attempt": number, "patch_error": str(exc)},
            )
            continue
        if not _specialist_patch_has_source_and_test(applied.get("paths", [])):
            failure = (
                "Autonomous improvement acceptance rejected the patch: it must change at least one "
                "production implementation file and one automated test file. Generic project "
                "validation alone cannot establish improvement completion."
            )
            attempts.append({
                "attempt": number, "summary": summary, "changed_files": applied.get("paths", []),
                "validation_ok": False, "acceptance_error": failure, "validation": [],
            })
            ledger_checkpoint(
                mission["id"],
                {"phase": "specialist_acceptance_rejected", "attempt": number,
                 "workspace_revision": git(target, "rev-parse", "HEAD")},
                {"passed": False, "attempt": number, "acceptance_error": failure},
            )
            continue
        checks = validation_checks_for_paths(applied.get("paths", []))
        review = review_before_tests(target, mission)
        if not review["ok"]:
            failure = "Pre-test review rejected patch: " + json.dumps(review["findings"], ensure_ascii=False)[:3500]
            attempts.append({"attempt": number, "summary": summary,
                             "changed_files": applied.get("paths", []),
                             "validation_ok": False, "pretest_review": review,
                             "validation": []})
            ledger_checkpoint(mission["id"],
                              {"phase": "pretest_review_rejected", "attempt": number,
                               "workspace_revision": git(target, "rev-parse", "HEAD")},
                              {"passed": False, "pretest_review": review})
            continue
        ledger_checkpoint(mission["id"],
                          {"phase": "pretest_review_passed", "attempt": number,
                           "changed_files": applied.get("paths", []),
                           "review": review,
                           "workspace_revision": git(target, "rev-parse", "HEAD")})
        # Select every suite required by the actual changed paths. A Python-only
        # result must never stand in for Worker or Android validation.
        checks = validation_checks_for_paths(applied.get("paths", []))
        minutes = max(1, int((deadline - time.monotonic()) / 60))
        result = validate({"checks": checks}, dict(mission, max_build_minutes=min(mission["max_build_minutes"], minutes)))
        attempts.append({"attempt": number, "summary": summary, "changed_files": applied.get("paths", []),
                         "validation_ok": bool(result.get("ok")), "validation": result.get("results", [])})
        if result.get("blocked"):
            ledger_finish(
                mission["id"], "blocked",
                {"phase": "validation_blocked", "attempt": number,
                 "workspace_revision": git(target, "rev-parse", "HEAD")},
                {"passed": False, "error": result.get("error", "Required validation environment is unavailable.")},
            )
            return {
                "ok": False, "operation": "autonomous", "status": "blocked",
                "mission_id": mission["id"], "workspace": str(target), "branch": branch,
                "changed_files": applied.get("paths", []), "attempts": attempts,
                "error": result.get("error", "Required validation environment is unavailable."),
                "evidence": result.get("evidence", "Validation is blocked; no success was recorded."),
            }
        ledger_checkpoint(mission["id"],
                          {"phase": "validation_complete", "attempt": number,
                           "workspace_revision": git(target, "rev-parse", "HEAD")},
                          {"passed": bool(result.get("ok")), "results": result.get("results", [])})
        if result.get("ok"):
            changed_files, commit_revision = commit_isolated_changes(
                target, mission, summary, result.get("workspace_file_sha256")
            )
            supervisor_evidence = {
                "attempt_id": result.get("attempt_id"),
                "receipt_sha256": result.get("receipt_sha256"),
                "workspace_digest": result.get("workspace_digest"),
            }
            record_validation_evidence(
                target, mission, summary, checks, result.get("results", []),
                commit_revision, base, supervisor_evidence=supervisor_evidence,
                workspace_file_sha256=result.get("workspace_file_sha256"),
            )
            ledger_finish(mission["id"], "completed",
                          {"phase": "committed_and_validated", "revision": commit_revision,
                           "base_revision": base},
                          {"passed": True, "checks": result.get("results", []),
                           "supervisor_evidence": supervisor_evidence})
            return {"ok": True, "operation": "autonomous", "mission_id": mission["id"],
                    "workspace": str(target), "branch": branch, "base_revision": base,
                    "revision": commit_revision, "summary": summary,
                    "changed_files": changed_files, "attempts": attempts,
                    "validation_attempt_id": supervisor_evidence["attempt_id"],
                    "validation_receipt_sha256": supervisor_evidence["receipt_sha256"],
                    "validation_workspace_digest": supervisor_evidence["workspace_digest"],
                    "validation_file_sha256": {
                        path: result.get("workspace_file_sha256", {})[path]
                        for path in changed_files
                        if path in result.get("workspace_file_sha256", {})
                    },
                    "evidence": "AI-generated scoped patch passed the applicable validation checks (" + ", ".join(checks) + "), then was committed locally in the isolated worktree. It was not pushed, merged or deployed."}
        failure = json.dumps(result.get("results", []), ensure_ascii=False)[-4500:]
    ledger_finish(mission["id"], "failed",
                  {"phase": "repair_budget_exhausted", "workspace_revision": git(target, "rev-parse", "HEAD")},
                  {"passed": False, "attempts": attempts, "failure": failure[:2000]})
    return {"ok": False, "operation": "autonomous", "mission_id": mission["id"],
            "workspace": str(target), "branch": branch,
            "changed_files": git(target, "diff", "--name-only").splitlines(), "attempts": attempts,
            "error": "No fully green result within the bounded repair/time budget; isolated changes retained for diagnosis.",
            "evidence": "Nothing was pushed, merged or deployed."}




def _task_transition(mission_id, task_id, status, checkpoint=None, evidence=None):
    record = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
    return _LEDGER.transition_task(
        mission_id, task_id, status, expected_revision=record["revision"],
        checkpoint=checkpoint, evidence=evidence, root=MISSION_LEDGER_ROOT,
    )


def _persist_repository_index(mission_id, index):
    path = MISSION_LEDGER_ROOT / (mission_id + ".repository-index.json")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise WorkspaceError("Repository index destination is unsafe.")
    os.chmod(path.parent, 0o700)
    fd, temporary_name = tempfile.mkstemp(prefix=".repository-index-", suffix=".tmp", dir=path.parent)
    temporary = Path(temporary_name)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(index, handle, ensure_ascii=False, separators=(",", ":"))
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        temporary.unlink(missing_ok=True)
    return path


def _specialist_patch_has_source_and_test(paths):
    """Require each specialist implementation patch to include source and test changes."""
    normalized = [Path(str(path)).as_posix().lower() for path in paths if isinstance(path, str)]
    test_changed = any(
        Path(path).name.startswith("test_") or ".test." in Path(path).name or
        ".spec." in Path(path).name or Path(path).name.endswith("test.kt")
        for path in normalized
    )
    source_suffixes = {".py", ".ts", ".tsx", ".js", ".jsx", ".kt", ".java", ".swift", ".go", ".rs"}
    source_changed = any(
        Path(path).suffix in source_suffixes and
        not (path.startswith("tests/") or "/tests/" in path) and
        not Path(path).name.startswith("test_") and
        ".test." not in Path(path).name and ".spec." not in Path(path).name
        for path in normalized
    )
    return source_changed and test_changed


def execute_next_task(request, mission):
    """Execute exactly one dependency-ready task and persist revision-bound evidence."""
    mission_id = mission["id"]
    record = _LEDGER.load_mission(mission_id, MISSION_LEDGER_ROOT)
    if record.get("approved_by_user") is not True:
        raise WorkspaceError("The durable mission has no recorded user approval.")
    # A process may die after marking a task running. Requeue only that interrupted
    # task; its isolated worktree and checkpoints remain available for recovery.
    interrupted = next((item for item in record["tasks"] if item["status"] == "running"), None)
    if interrupted:
        record = _LEDGER.transition_task(
            mission_id, interrupted["id"], "pending",
            expected_revision=record["revision"],
            checkpoint={"resume_reason": "executor restarted; retained workspace and evidence"},
            root=MISSION_LEDGER_ROOT,
        )
    task = _LEDGER.next_ready_task(record)
    if task is None:
        completed = all(item["status"] == "completed" for item in record["tasks"])
        return {
            "ok": completed, "operation": "execute_next_task",
            "mission_id": mission_id, "status": "completed" if completed else "blocked",
            "next_task": None,
            "evidence": "No dependency-ready pending task exists. Inspect failed, blocked, or cancelled tasks before continuing.",
        }

    base = request.get("base_revision")
    if not isinstance(base, str):
        base = git(ROOT, "rev-parse", "HEAD")
    target, branch = ensure_worktree(mission, base)
    record = _task_transition(
        mission_id, task["id"], "running",
        checkpoint={"phase": "task_started", "base_revision": base, "branch": branch,
                    "title": task["title"]},
    )
    if task["id"] == "repo_intelligence":
        scanner_path = Path(__file__).with_name("jarvis_repository_intelligence.py")
        spec = importlib.util.spec_from_file_location("jarvis_repository_intelligence", scanner_path)
        if spec is None or spec.loader is None:
            raise WorkspaceError("Repository intelligence scanner is unavailable.")
        scanner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(scanner)
        index = scanner.build_index(target)
        index_path = _persist_repository_index(mission_id, index)
        evidence = {
            "passed": True, "kind": "repository_index",
            "indexed_files": index["summary"]["indexed_files"],
            "test_file_count": index["summary"]["test_file_count"],
            "excluded_secret_path_count": index["summary"]["excluded_secret_path_count"],
            "workspace_revision": git(target, "rev-parse", "HEAD"),
            "index_path": str(index_path),
        }
        record = _task_transition(
            mission_id, task["id"], "completed",
            checkpoint={"phase": "repository_index_persisted", "index_path": str(index_path)},
            evidence=evidence,
        )
        next_task = _LEDGER.next_ready_task(record)
        return {
            "ok": True, "operation": "execute_next_task", "mission_id": mission_id,
            "task_id": task["id"], "status": "completed", "indexed_files": evidence["indexed_files"],
            "test_file_count": evidence["test_file_count"], "next_task": next_task,
            "evidence": "Bounded secret-aware repository index created and persisted with file mode 0600. No source files were changed.",
        }

    index_path = MISSION_LEDGER_ROOT / (mission_id + ".repository-index.json")
    if not index_path.is_file() or index_path.is_symlink():
        _task_transition(mission_id, task["id"], "blocked",
                         checkpoint={"reason": "repository intelligence prerequisite has no persisted index"})
        raise WorkspaceError("Repository intelligence must complete before specialist implementation.")
    index_text = index_path.read_text(encoding="utf-8")
    if len(index_text) > 1000000:
        raise WorkspaceError("Persisted repository index exceeds the bounded executor context.")
    roadmap_item = next(
        (item for item in _ROADMAP.SPECIALIST_ROADMAP if item["id"] == task["id"]),
        None,
    )
    acceptance = task["title"]
    if roadmap_item is not None:
        acceptance += "\\nAcceptance requirements:\\n- " + "\\n- ".join(
            str(item) for item in roadmap_item.get("acceptance", [])
        )
    failure = ""
    attempts = []
    for attempt in range(1, 3):
        extra = (
            "\\nRepository index summary:\\n" + index_text[:5000]
            + "\\nSpecialist task and acceptance contract:\\n" + acceptance[:1200]
        )
        if failure:
            extra += "\\nPrevious validation failure:\\n" + failure[:3500]
            extra += "\\nCurrent scoped diff:\\n" + git(target, "diff", "--", *mission["allowed_paths"])[:2500]
        context = model_context(target, mission, extra)
        prompt = (
            "You are JARVIS's autonomous specialist implementation engineer. Implement exactly one roadmap task.\\n"
            "Task: " + acceptance + "\\n"
            "Use the repository index and actual source context. Implement real production behavior, not placeholders, labels, or documentation-only claims. "
            "Add or update automated tests that prove the acceptance contract. "
            "Return a minimal unified Git patch touching only these approved paths: "
            + ", ".join(mission["allowed_paths"]) + ". Never edit credentials, protected files, signing material, production infrastructure, "
            "or generated outputs. Do not invent APIs. Return ONLY JSON with summary and patch keys. "
            "Patch must begin 'diff --git ' and be at most 6000 UTF-8 bytes. If safe implementation is not possible, return an empty patch."
        )
        try:
            summary, patch = parse_ai_patch(ask_model(prompt, context))
        except WorkspaceError as exc:
            failure = "AI specialist patch response was rejected: " + str(exc)
            attempts.append({
                "attempt": attempt, "summary": "Rejected malformed specialist patch response",
                "changed_files": [], "validation_ok": False, "results": [],
                "patch_error": str(exc),
            })
            _task_transition(
                mission_id, task["id"], "running",
                checkpoint={"phase": "patch_rejected", "attempt": attempt,
                            "workspace_revision": git(target, "rev-parse", "HEAD")},
                evidence={"passed": False, "attempt": attempt, "patch_error": str(exc)},
            )
            continue
        if not patch:
            break
        try:
            applied = apply_patch({"patch": patch}, mission)
        except WorkspaceError as exc:
            failure = "Specialist patch application failed: " + str(exc)
            attempts.append({
                "attempt": attempt, "summary": summary,
                "changed_files": [], "validation_ok": False, "results": [],
                "patch_error": str(exc),
            })
            _task_transition(
                mission_id, task["id"], "running",
                checkpoint={"phase": "patch_rejected", "attempt": attempt,
                            "workspace_revision": git(target, "rev-parse", "HEAD")},
                evidence={"passed": False, "attempt": attempt, "patch_error": str(exc)},
            )
            continue
        if not _specialist_patch_has_source_and_test(applied["paths"]):
            failure = (
                "Specialist acceptance rejected the patch: it must change at least one "
                "production implementation file and one automated test file. Generic "
                "project validation alone cannot establish specialist completion."
            )
            attempts.append({
                "attempt": attempt, "summary": summary, "changed_files": applied["paths"],
                "validation_ok": False, "acceptance_error": failure, "results": [],
            })
            _task_transition(
                mission_id, task["id"], "running",
                checkpoint={"phase": "specialist_acceptance_rejected", "attempt": attempt,
                            "workspace_revision": git(target, "rev-parse", "HEAD")},
                evidence={"passed": False, "attempt": attempt, "acceptance_error": failure},
            )
            continue
        review = review_before_tests(target, mission)
        if not review["ok"]:
            failure = "Pre-test review rejected patch: " + json.dumps(review["findings"], ensure_ascii=False)[:3500]
            attempts.append({
                "attempt": attempt, "summary": summary, "changed_files": applied["paths"],
                "validation_ok": False, "pretest_review": review, "results": [],
            })
            _task_transition(
                mission_id, task["id"], "running",
                checkpoint={"phase": "pretest_review_rejected", "attempt": attempt,
                            "workspace_revision": git(target, "rev-parse", "HEAD")},
                evidence={"passed": False, "attempt": attempt, "pretest_review": review},
            )
            continue
        checks = validation_checks_for_paths(applied["paths"])
        result = validate({"checks": checks}, mission)
        attempts.append({
            "attempt": attempt, "summary": summary, "changed_files": applied["paths"],
            "validation_ok": bool(result.get("ok")), "pretest_review": review,
            "results": result.get("results", []),
        })
        if result.get("blocked"):
            record = _task_transition(
                mission_id, task["id"], "blocked",
                checkpoint={"phase": "validation_blocked", "attempt": attempt,
                            "workspace_revision": git(target, "rev-parse", "HEAD")},
                evidence={"passed": False, "attempt": attempt, "error": result.get("error", "")},
            )
            return {
                "ok": False, "operation": "execute_next_task", "mission_id": mission_id,
                "task_id": task["id"], "status": "blocked", "attempts": attempts,
                "error": result.get("error", "Required validation environment is unavailable."),
                "next_task": _LEDGER.next_ready_task(record),
            }
        _task_transition(
            mission_id, task["id"], "running",
            checkpoint={"phase": "validation_complete", "attempt": attempt,
                        "workspace_revision": git(target, "rev-parse", "HEAD")},
            evidence={"passed": bool(result.get("ok")), "attempt": attempt,
                      "checks": checks, "results": result.get("results", [])},
        )
        if result.get("ok"):
            validated_hashes = result.get("workspace_file_sha256")
            if not isinstance(validated_hashes, dict) or any(
                path not in validated_hashes for path in applied["paths"]
            ):
                record = _task_transition(
                    mission_id, task["id"], "blocked",
                    checkpoint={"phase": "validated_file_manifest_incomplete", "attempt": attempt},
                    evidence={"passed": False, "attempt": attempt,
                              "error": "Verified workspace manifest omitted one or more changed-file hashes."},
                )
                return {
                    "ok": False, "operation": "execute_next_task", "mission_id": mission_id,
                    "task_id": task["id"], "status": "blocked", "attempts": attempts,
                    "error": "Verified workspace manifest omitted one or more changed-file hashes.",
                    "next_task": _LEDGER.next_ready_task(record),
                }
            changed, revision = commit_isolated_changes(
                target, mission, summary, validated_hashes
            )
            supervisor_evidence = {
                "attempt_id": result.get("attempt_id"),
                "workspace_digest": result.get("workspace_digest"),
                "receipt_sha256": result.get("receipt_sha256"),
            }
            record_validation_evidence(
                target, mission, summary, checks, result["results"], revision, base,
                supervisor_evidence=supervisor_evidence,
                workspace_file_sha256=validated_hashes,
            )
            record = _task_transition(
                mission_id, task["id"], "completed",
                checkpoint={"phase": "committed_and_validated", "revision": revision,
                            "base_revision": base},
                evidence={"passed": True, "revision": revision, "changed_files": changed,
                          "checks": result["results"], "supervisor_evidence": supervisor_evidence},
            )
            return {
                "ok": True, "operation": "execute_next_task", "mission_id": mission_id,
                "task_id": task["id"], "status": "completed", "revision": revision,
                "changed_files": changed, "attempts": attempts,
                "validation_attempt_id": supervisor_evidence["attempt_id"],
                "validation_receipt_sha256": supervisor_evidence["receipt_sha256"],
                "validation_workspace_digest": supervisor_evidence["workspace_digest"],
                "validation_file_sha256": {
                    path: result["workspace_file_sha256"][path]
                    for path in changed
                    if path in result.get("workspace_file_sha256", {})
                },
                "next_task": _LEDGER.next_ready_task(record),
                "evidence": "One specialist task was implemented in an isolated worktree, passed the applicable checks (" + ", ".join(checks) + "), and was committed locally. Nothing was pushed, merged, or deployed.",
            }
        failure = json.dumps(result.get("results", []), ensure_ascii=False)[-4500:]
    record = _task_transition(
        mission_id, task["id"], "failed",
        checkpoint={"phase": "bounded_repair_exhausted", "workspace_revision": git(target, "rev-parse", "HEAD")},
        evidence={"passed": False, "attempts": attempts, "failure": failure[:2000]},
    )
    return {
        "ok": False, "operation": "execute_next_task", "mission_id": mission_id,
        "task_id": task["id"], "status": "failed", "attempts": attempts,
        "error": "No validated implementation was produced within the bounded repair budget. The isolated workspace was retained for diagnosis.",
        "next_task": _LEDGER.next_ready_task(record),
    }



def run_mission(request, mission):
    """Advance a durable specialist mission through a small bounded batch.

    Each specialist still uses execute_next_task's isolated worktree, explicit
    mission approval, validation suite, repair budget, and revision-bound ledger
    evidence. A batch stops on the first failed/blocked task and can be resumed
    by invoking this operation again with the same mission ID and base revision.
    """
    max_tasks = request.get("max_tasks", 1)
    if isinstance(max_tasks, bool) or not isinstance(max_tasks, int) or not 1 <= max_tasks <= 2:
        raise WorkspaceError("max_tasks must be an integer between 1 and 2.")

    base = request.get("base_revision")
    if not isinstance(base, str):
        base = git(ROOT, "rev-parse", "HEAD")
    if not re.fullmatch(r"[0-9a-f]{40}", base):
        raise WorkspaceError("A full base commit SHA is required for mission execution.")

    # The Termux bridge has a 30-minute subprocess ceiling. Bound each validation
    # pass to four minutes and each invocation to at most two specialist tasks so
    # two repair attempts plus gateway calls fit inside that ceiling with headroom.
    bounded_mission = dict(mission)
    bounded_mission["max_build_minutes"] = min(mission["max_build_minutes"], 4)
    progress = []
    for _ in range(max_tasks):
        result = execute_next_task({"base_revision": base}, bounded_mission)
        progress.append({
            "task_id": result.get("task_id"),
            "status": result.get("status"),
            "revision": result.get("revision"),
            "changed_files": result.get("changed_files", []),
            "attempts": result.get("attempts", []),
        })
        if not result.get("ok"):
            return {
                "ok": False, "operation": "run_mission", "mission_id": mission["id"],
                "status": result.get("status", "failed"), "base_revision": base,
                "completed_in_batch": sum(item["status"] == "completed" for item in progress),
                "progress": progress, "next_task": result.get("next_task"),
                "error": result.get("error", "A specialist task did not complete successfully."),
                "evidence": "Execution stopped at the first failed or blocked task. The durable ledger and isolated workspace were retained; rerun the same mission after diagnosis or repair.",
            }
        next_task = result.get("next_task")
        if next_task is None:
            return {
                "ok": True, "operation": "run_mission", "mission_id": mission["id"],
                "status": "completed", "base_revision": base,
                "completed_in_batch": sum(item["status"] == "completed" for item in progress),
                "progress": progress, "next_task": None,
                "evidence": "The durable mission reports no remaining dependency-ready task. Completion is based on the ledger and task evidence, not the batch size.",
            }

    return {
        "ok": True, "operation": "run_mission", "mission_id": mission["id"],
        "status": "paused", "base_revision": base,
        "completed_in_batch": sum(item["status"] == "completed" for item in progress),
        "progress": progress, "next_task": next_task,
        "evidence": "The configured per-invocation task budget was reached. The mission remains resumable; invoke run_mission again with the same mission ID and base revision to continue.",
    }


def validation_report_path(mission):
    return WORKSPACES / (mission["id"] + ".validation.json")


def record_validation_evidence(target, mission, summary, checks, results, revision, base_revision,
                               *, supervisor_evidence=None, workspace_file_sha256=None):
    if (not isinstance(revision, str) or not re.fullmatch(r"[0-9a-f]{40}", revision)
            or not isinstance(base_revision, str) or not re.fullmatch(r"[0-9a-f]{40}", base_revision)):
        raise WorkspaceError("Validation evidence must be bound to full immutable source revisions.")
    if (not isinstance(summary, str) or not isinstance(checks, list) or not checks
            or len(set(checks)) != len(checks)
            or any(not isinstance(item, str) or item not in CHECKS for item in checks)
            or not isinstance(results, list) or not results
            or any(not isinstance(item, dict)
                   or isinstance(item.get("exit_code"), bool)
                   or not isinstance(item.get("exit_code"), int)
                   or item.get("exit_code") != 0
                   or (item.get("check") not in checks and item.get("check") != "worker_install")
                   for item in results)):
        raise WorkspaceError("Validation evidence must contain only passing results for the requested checks.")
    if not isinstance(supervisor_evidence, dict):
        raise WorkspaceError("A verified supervisor receipt is required before validation evidence can be persisted.")
    attempt_id = supervisor_evidence.get("attempt_id")
    workspace_digest = supervisor_evidence.get("workspace_digest")
    receipt_sha256 = supervisor_evidence.get("receipt_sha256")
    if (not isinstance(attempt_id, str) or not MISSION_ID.fullmatch(attempt_id)
            or not isinstance(workspace_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", workspace_digest)
            or not isinstance(receipt_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", receipt_sha256)):
        raise WorkspaceError("Supervisor evidence must include a valid attempt ID, workspace digest, and signed receipt digest.")
    if (not isinstance(workspace_file_sha256, dict) or not workspace_file_sha256
            or len(workspace_file_sha256) > 500):
        raise WorkspaceError("Verified per-file hashes are required for durable validation provenance.")
    canonical_file_hashes = {}
    for relative, digest in workspace_file_sha256.items():
        if (not isinstance(relative, str) or not relative or relative.startswith("/")
                or chr(92) in relative
                or any(part in ("", ".", "..") for part in relative.split("/"))
                or Path(relative).as_posix() != relative
                or not allowed_path(relative, mission["allowed_paths"])
                or PROTECTED.search(relative)
                or not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise WorkspaceError("Verified per-file validation manifest contains an unsafe path or invalid digest.")
        canonical_file_hashes[relative] = digest
    report = {
        "mission_id": mission["id"], "base_revision": base_revision,
        "revision": revision, "summary": summary[:500],
        "checks": checks,
        "results": results,
        "workspace_digest": workspace_digest,
        "validated_file_sha256": canonical_file_hashes,
        "supervisor_evidence": {
            "attempt_id": attempt_id,
            "workspace_digest": workspace_digest,
            "receipt_sha256": receipt_sha256,
        },
        "validated_at_ms": int(time.time() * 1000),
    }
    path = validation_report_path(mission)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.parent.is_symlink() or path.is_symlink():
        raise WorkspaceError("Validation evidence path cannot contain symbolic links.")
    try:
        path.parent.chmod(0o700)
    except OSError as exc:
        raise WorkspaceError("Validation evidence directory permissions could not be secured.") from exc
    encoded = json.dumps(report, separators=(",", ":"), allow_nan=False).encode("utf-8") + b"\n"
    fd, temporary = tempfile.mkstemp(prefix=".validation-", dir=path.parent)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as stream:
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
        os.chmod(path, 0o600)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
    return path


def publish_draft_pr(request, mission):
    now_ms = int(time.time() * 1000)
    if mission.get("publish_draft_pr_approved_by_user") is not True:
        raise WorkspaceError("Publishing requires a separate explicit user approval.")
    approved_at = mission.get("publish_draft_pr_approved_at_ms")
    expires_at = mission.get("publish_draft_pr_expires_at_ms")
    if (not isinstance(approved_at, int) or not isinstance(expires_at, int)
            or approved_at > now_ms or expires_at <= now_ms
            or expires_at <= approved_at or expires_at - approved_at > 60 * 60 * 1000):
        raise WorkspaceError("Draft PR approval is missing, expired, or exceeds the one-hour approval window.")
    target = workspace_for(mission)
    if not target.is_dir():
        raise WorkspaceError("Mission workspace does not exist.")
    branch = git(target, "branch", "--show-current")
    if branch != "jarvis/self-improve/" + mission["id"]:
        raise WorkspaceError("Workspace branch does not match the mission's fixed branch identity.")
    if git(target, "status", "--porcelain"):
        raise WorkspaceError("Draft PR delivery requires a clean, committed workspace.")
    head = git(target, "rev-parse", "HEAD")
    base = request.get("base_revision")
    if not isinstance(base, str) or not re.fullmatch(r"[0-9a-f]{40}", base):
        raise WorkspaceError("A full verified base_revision is required for draft PR delivery.")
    ancestor = run(["git", "merge-base", "--is-ancestor", base, head], target, 30)
    if ancestor.returncode:
        raise WorkspaceError("The approved base revision is not an ancestor of the improvement commit.")
    changed = git(target, "diff", "--name-only", base + ".." + head).splitlines()
    if not changed or any(not allowed_path(path, mission["allowed_paths"]) for path in changed):
        raise WorkspaceError("Committed changes are empty or outside the approved mission scope.")
    expected_checks = validation_checks_for_paths(changed)
    report_path = validation_report_path(mission)
    if not report_path.is_file():
        raise WorkspaceError("No successful autonomous validation report exists for this mission.")
    try:
        report = json.loads(report_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise WorkspaceError("The validation evidence report is unreadable.")
    supervisor_evidence = report.get("supervisor_evidence")
    workspace_digest = report.get("workspace_digest")
    if (report.get("mission_id") != mission["id"] or report.get("revision") != head
            or report.get("base_revision") != base
            or report.get("checks") != expected_checks
            or not isinstance(report.get("results"), list) or not report["results"]
            or any(item.get("exit_code") != 0 for item in report["results"])
            or not set(expected_checks).issubset(
                {item.get("check") for item in report["results"]})
            or not isinstance(workspace_digest, str)
            or not re.fullmatch(r"[0-9a-f]{64}", workspace_digest)
            or not isinstance(supervisor_evidence, dict)
            or supervisor_evidence.get("workspace_digest") != workspace_digest
            or not isinstance(supervisor_evidence.get("attempt_id"), str)
            or not MISSION_ID.fullmatch(supervisor_evidence["attempt_id"])
            or not isinstance(supervisor_evidence.get("receipt_sha256"), str)
            or not re.fullmatch(r"[0-9a-f]{64}", supervisor_evidence["receipt_sha256"])):
        raise WorkspaceError(
            "Draft PR delivery requires exact-revision validation plus a verified supervisor receipt bound to the staged workspace."
        )
    remote = git(target, "remote", "get-url", "origin")
    if not re.search(r"(?:github\.com[:/])Manekdm13/Jarvis-ai-android-(?:\.git)?$", remote, re.IGNORECASE):
        raise WorkspaceError("Origin is not the exact approved JARVIS GitHub repository.")
    auth = run(["gh", "auth", "status", "--hostname", "github.com"], target, 30)
    if auth.returncode:
        raise WorkspaceError("GitHub CLI authentication is unavailable; no branch was pushed.")
    pushed = run(["git", "push", "--set-upstream", "origin", branch], target, 180)
    if pushed.returncode:
        raise WorkspaceError("Branch push failed: " + redact_model_context(pushed.stdout[-1200:]))
    summary = str(report.get("summary") or "Autonomous JARVIS improvement")[:180]
    title = "feat(self-improvement): " + re.sub(r"[^a-zA-Z0-9 .:_-]", "", summary)[:100]
    body = (
        "## JARVIS autonomous improvement\n\n"
        + str(report.get("summary") or "Validated improvement")[:500]
        + "\n\n## Validation evidence\n"
        + "\n".join("- " + check + ": passed" for check in expected_checks)
        + "\n\nMission: " + mission["id"]
        + "\nBase: " + base + "\nCommit: " + head
        + "\n\nThis is a draft for human review. It has not been merged or deployed."
    )
    created = run(["gh", "pr", "create", "--draft", "--base", "main", "--head", branch,
                   "--title", title, "--body", body], target, 120)
    if created.returncode:
        raise WorkspaceError("Branch was pushed, but draft PR creation failed: " + redact_model_context(created.stdout[-1200:]))
    match = re.search(r"https://github\.com/Manekdm13/Jarvis-ai-android-/pull/[0-9]+", created.stdout)
    return {"ok": True, "operation": "publish_draft_pr", "mission_id": mission["id"],
            "branch": branch, "revision": head, "draft_pr_url": match.group(0) if match else None,
            "evidence": "Exact validated commit was pushed and a draft PR was created. No merge, deployment, or release was performed."}


@contextmanager
def mission_execution_lock(mission_id: str):
    """Serialize every mutating CLI operation for one mission across processes.

    The kernel releases flock automatically on process exit, so a crashed worker
    cannot leave a permanent stale lease. A competing poll fails closed instead
    of recovering a live task or sharing its isolated worktree.
    """
    if not isinstance(mission_id, str) or not MISSION_ID.fullmatch(mission_id):
        raise WorkspaceError("Invalid mission ID for execution lock.")
    MISSION_LEDGER_ROOT.mkdir(mode=0o700, parents=True, exist_ok=True)
    if MISSION_LEDGER_ROOT.is_symlink():
        raise WorkspaceError("Mission execution lock directory is unsafe.")
    lock_path = MISSION_LEDGER_ROOT / (mission_id + ".execution.lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(lock_path, flags, 0o600)
    except OSError as exc:
        raise WorkspaceError("Unable to open safe mission execution lock.") from exc
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "a+") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise WorkspaceError(
                    "This mission already has an active executor; concurrent poll was rejected."
                ) from exc
            yield
    finally:
        # fdopen owns and closes fd once entered; close explicitly only if setup
        # failed before ownership transferred.
        try:
            os.close(fd)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=("inspect", "apply", "validate", "autonomous", "plan_specialists", "execute_next_task", "run_mission", "start_or_resume_mission", "attach_execution_approval", "publish_draft_pr"))
    parser.add_argument("--request", required=True, help="JSON request from the authenticated device task bridge")
    args = parser.parse_args()
    try:
        request = json.loads(args.request)
        if not isinstance(request, dict):
            raise WorkspaceError("Request must be a JSON object.")
        mission = validate_mission(request)
        operation = {"inspect": inspect, "apply": apply_patch, "validate": validate, "autonomous": autonomous_improve, "plan_specialists": plan_specialists, "execute_next_task": execute_next_task, "run_mission": run_mission, "start_or_resume_mission": start_or_resume_mission, "attach_execution_approval": attach_execution_approval_operation, "publish_draft_pr": publish_draft_pr}[args.operation]
        if args.operation in {"autonomous", "plan_specialists", "execute_next_task", "run_mission", "start_or_resume_mission", "attach_execution_approval", "publish_draft_pr"}:
            with mission_execution_lock(mission["id"]):
                result = operation(request, mission)
        else:
            result = operation(request, mission)
        print(json.dumps(result, separators=(",", ":")))
        return 0 if result.get("ok") else 2
    except (WorkspaceError, ValueError, OSError, json.JSONDecodeError) as exc:
        print(json.dumps({"ok": False, "operation": args.operation, "error": str(exc)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
