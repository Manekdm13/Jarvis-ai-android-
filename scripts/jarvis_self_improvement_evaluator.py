#!/usr/bin/env python3
"""Evidence-based evaluator and decision engine for continuous JARVIS improvement.

This module is deterministic: it ranks persisted mission/test evidence, respects
the mission dependency graph, and returns an auditable decision. It does not
grant permissions or execute changes.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any


def _walk(value: Any):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk(child)


def _task_signal(task: dict) -> tuple[int, str, list[str]]:
    status = task.get("status")
    evidence = task.get("evidence") if isinstance(task.get("evidence"), list) else []
    reasons: list[str] = []
    score = 0
    if status in ("failed", "blocked"):
        score = 100
        reasons.append("specialist task status is " + str(status))
    if not evidence:
        score = max(score, 85)
        reasons.append("no persisted acceptance evidence")
    else:
        evidence_nodes = list(_walk(evidence))
        failures = [item for item in evidence_nodes
                    if isinstance(item, dict) and item.get("passed") is False]
        if failures:
            score = max(score, 98)
            reasons.append(str(len(failures)) + " failed evidence signal(s)")
        elif not any(isinstance(item, dict) and item.get("passed") is True
                     for item in evidence_nodes):
            score = max(score, 80)
            reasons.append("evidence does not explicitly record a pass")
        elif status == "completed":
            reasons.append("completed task has passing recorded evidence")
        elif status == "pending":
            score = max(score, 70)
            reasons.append("pending task has prior passing evidence but is not durably completed")
    return score, str(task.get("title") or task.get("id") or "specialist"), reasons


def _has_passing_acceptance_evidence(task: dict) -> bool:
    """A completed prerequisite must carry explicit, failure-free acceptance evidence."""
    evidence = task.get("evidence")
    if not isinstance(evidence, list) or not evidence:
        return False
    nodes = list(_walk(evidence))
    return (
        any(isinstance(item, dict) and item.get("passed") is True for item in nodes)
        and not any(isinstance(item, dict) and item.get("passed") is False for item in nodes)
    )


def _dependencies_ready(task: dict, tasks_by_id: dict[str, dict]) -> tuple[bool, list[str]]:
    """A task is eligible only after every prerequisite is completed and evidence-backed."""
    dependencies = task.get("depends_on", [])
    if not isinstance(dependencies, list):
        return False, ["dependency list is malformed"]
    waiting = []
    for dependency in dependencies:
        if not isinstance(dependency, str) or dependency not in tasks_by_id:
            waiting.append(str(dependency))
            continue
        prerequisite = tasks_by_id[dependency]
        if prerequisite.get("status") != "completed" or not _has_passing_acceptance_evidence(prerequisite):
            waiting.append(dependency)
    return not waiting, waiting


def evaluate_and_decide(
    mission: dict, state: dict, *, pending_only: bool = False
) -> dict:
    """Score persisted specialist evidence and choose one dependency-ready objective.

    pending_only is used by the initial specialist DAG scheduler: a failed
    historical item must not divert the live batch away from an executable
    pending task. The standing maintenance evaluator keeps the default behavior
    and can select a failed/blocked task for a bounded repair cycle.
    """
    if not isinstance(pending_only, bool):
        raise ValueError("pending_only must be a boolean.")
    if not isinstance(mission, dict) or not isinstance(mission.get("tasks"), list):
        raise ValueError("A mission record with a task list is required.")
    if not isinstance(state, dict):
        raise ValueError("Continuous-improvement state must be an object.")

    tasks = [task for task in mission["tasks"] if isinstance(task, dict)]
    tasks_by_id = {str(task.get("id")): task for task in tasks if task.get("id")}
    completed = sum(1 for task in tasks if task.get("status") == "completed")
    blocked = sum(1 for task in tasks if task.get("status") in ("failed", "blocked"))
    evidence_count = sum(len(task.get("evidence", [])) for task in tasks
                         if isinstance(task.get("evidence"), list))
    candidates = []
    dependency_wait = []
    for task in tasks:
        task_id = str(task.get("id") or "unknown")
        if pending_only and task.get("status") != "pending":
            continue
        ready, waiting_for = _dependencies_ready(task, tasks_by_id)
        if not ready:
            dependency_wait.append({"target_id": task_id, "waiting_for": waiting_for})
            continue
        # A running task is already owned by an executor; do not dispatch a
        # competing improvement against the same objective.
        if task.get("status") == "running":
            continue
        score, title, reasons = _task_signal(task)
        if score:
            candidates.append({
                "target_id": task_id,
                "target": title,
                "score": score,
                "reasons": reasons,
                "source": "mission_ledger",
            })

    history = state.get("cycle_history", [])
    if not isinstance(history, list):
        history = []
    recent = history[-10:]
    recent_no_change = [item for item in recent
                        if isinstance(item, dict) and item.get("outcome") == "no_change"]
    recent_improvements = [item for item in recent
                           if isinstance(item, dict) and item.get("outcome") == "improved"]
    recent_failures = [item for item in recent
                       if isinstance(item, dict) and item.get("outcome") == "failed"]

    for item in recent_failures:
        target_id = item.get("target_id")
        if not isinstance(target_id, str):
            continue
        # Historical retries are candidates only if their current ledger task
        # still exists and all prerequisites remain satisfied.
        current = tasks_by_id.get(target_id)
        if current is None or current.get("status") not in ("failed", "blocked"):
            # A historical failed cycle must never resurrect a specialist that
            # has since completed or is currently owned by another executor.
            continue
        if not _dependencies_ready(current, tasks_by_id)[0]:
            continue
        if any(candidate["target_id"] == target_id for candidate in candidates):
            continue
        candidates.append({
            "target_id": target_id,
            "target": str(item.get("target") or target_id),
            "score": 96,
            "reasons": ["previous improvement attempt failed validation"],
            "source": "cycle_history",
        })

    # Recent successful improvements are also rotated behind untouched gaps.
    # This prevents the standing loop from repeatedly selecting the same still-open
    # roadmap item when its child repair cycle has improved code but has not yet
    # completed the specialist's full acceptance contract.
    improved_targets = {
        item.get("target_id") for item in recent_improvements
        if isinstance(item.get("target_id"), str)
    }
    no_change_targets = {
        item.get("target_id") for item in recent_no_change
        if isinstance(item.get("target_id"), str)
    }
    for candidate in candidates:
        if candidate["target_id"] in improved_targets:
            candidate["score"] = max(1, candidate["score"] - 20)
            candidate["reasons"].append("recent verified improvement; rotate to another gap")
        if candidate["target_id"] in no_change_targets:
            candidate["score"] = max(1, candidate["score"] - 25)
            candidate["reasons"].append("recent no-change attempt; deprioritized")

    candidates.sort(key=lambda item: (-item["score"], item["target_id"]))
    selected = candidates[0] if candidates and candidates[0]["score"] > 0 else None
    if selected:
        objective = (
            "Investigate and improve specialist '" + selected["target_id"] + "': "
            + selected["target"] + ". Evidence: " + "; ".join(selected["reasons"]) + ". "
            "First reproduce or measure the weakness, then make one minimal scoped change "
            "and run relevant regression checks."
        )
        rationale = "Highest-scoring dependency-ready evidence-backed weakness selected by deterministic ranking."
        decision_type = "targeted_repair_or_quality_improvement"
    elif dependency_wait:
        waiting_ids = sorted({item["target_id"] for item in dependency_wait})
        objective = (
            "Resolve the earliest incomplete prerequisite in the specialist mission DAG "
            "before evaluating dependent work. Waiting tasks: " + ", ".join(waiting_ids[:12]) + "."
        )
        rationale = "No eligible dependent task may be selected until its declared prerequisites are complete."
        decision_type = "dependency_unblock"
    else:
        objective = (
            "Improve cross-specialist integration reliability: inspect Brain routing, "
            "tool contracts, shared memory/context hand-offs, and end-to-end regression "
            "coverage. Identify one measurable gap before changing code."
        )
        rationale = "No unresolved specialist evidence gap was found; selected cross-specialist integration evaluation."
        decision_type = "cross_specialist_integration"

    payload = {
        "schema_version": 1,
        "mission_id": str(mission.get("mission_id") or ""),
        "task_count": len(mission["tasks"]),
        "completed_task_count": completed,
        "blocked_or_failed_task_count": blocked,
        "persisted_evidence_count": evidence_count,
        "dependency_wait_count": len(dependency_wait),
        "dependency_waiting_task_ids": sorted({item["target_id"] for item in dependency_wait}),
        "recent_no_change_count": len(recent_no_change),
        "recent_improvement_count": len(recent_improvements),
        "recent_failed_cycle_count": len(recent_failures),
        "candidate_count": len(candidates),
        "selected": selected,
        "decision_type": decision_type,
        "objective": objective,
        "rationale": rationale,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    payload["evaluation_id"] = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return payload
