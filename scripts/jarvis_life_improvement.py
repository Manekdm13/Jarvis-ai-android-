#!/usr/bin/env python3
"""User-led real-life improvement plans with measurable, evidence-based reviews.

This module creates plans only. It does not diagnose, prescribe, spend money,
contact people, control devices, or execute personal actions on the user's behalf.
"""
from __future__ import annotations

import hashlib
import json
import math
from typing import Any

DOMAINS = {
    "learning", "career", "productivity", "wellbeing",
    "relationships", "financial_habits", "personal_growth", "other",
}
MAX_ACTIONS = 12
MAX_TEXT = 500
MAX_REVIEW_DAYS = 30


class LifeImprovementError(ValueError):
    """A proposed life-improvement plan is incomplete or unsafe."""


def _text(value: Any, field: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str):
        raise LifeImprovementError(field + " must be text.")
    normalized = " ".join(value.split())
    if not normalized or len(normalized) > limit:
        raise LifeImprovementError(field + " must contain 1 to " + str(limit) + " characters.")
    return normalized


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise LifeImprovementError(field + " must be a finite number.")
    try:
        result = float(value)
    except (OverflowError, ValueError) as exc:
        raise LifeImprovementError(field + " must be a finite number.") from exc
    if not math.isfinite(result):
        raise LifeImprovementError(field + " must be a finite number.")
    return result


def build_life_mission(
    *,
    goal: str,
    domain: str,
    actions: list[str],
    success_metric: str,
    baseline: int | float,
    target: int | float,
    direction: str,
    review_interval_days: int = 7,
) -> dict:
    """Build a bounded user-led plan from an explicitly supplied goal and actions."""
    normalized_goal = _text(goal, "goal")
    normalized_metric = _text(success_metric, "success_metric", 200)
    if not isinstance(domain, str) or domain not in DOMAINS:
        raise LifeImprovementError("domain must be one of the supported life-improvement domains.")
    if direction not in ("increase", "decrease"):
        raise LifeImprovementError("direction must be increase or decrease.")
    start = _number(baseline, "baseline")
    finish = _number(target, "target")
    if start == finish:
        raise LifeImprovementError("baseline and target must differ.")
    if direction == "increase" and finish <= start:
        raise LifeImprovementError("an increasing metric requires a target above baseline.")
    if direction == "decrease" and finish >= start:
        raise LifeImprovementError("a decreasing metric requires a target below baseline.")
    if (not isinstance(review_interval_days, int) or isinstance(review_interval_days, bool)
            or not 1 <= review_interval_days <= MAX_REVIEW_DAYS):
        raise LifeImprovementError("review_interval_days must be between 1 and 30.")
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_ACTIONS:
        raise LifeImprovementError("provide between 1 and 12 user-chosen actions.")
    normalized_actions = [_text(action, "action", 240) for action in actions]
    if len({item.casefold() for item in normalized_actions}) != len(normalized_actions):
        raise LifeImprovementError("actions must be unique.")

    identity = {
        "goal": normalized_goal,
        "domain": domain,
        "actions": normalized_actions,
        "metric": normalized_metric,
        "baseline": start,
        "target": finish,
        "direction": direction,
    }
    mission_id = "life-" + hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:20]
    tasks = []
    for index, action in enumerate(normalized_actions, start=1):
        task_id = "action-" + str(index).zfill(2)
        tasks.append({
            "id": task_id,
            "title": action,
            "depends_on": ["action-" + str(index - 1).zfill(2)] if index > 1 else [],
            "status": "pending",
            "evidence": [],
        })
    return {
        "schema_version": 1,
        "mission_id": mission_id,
        "kind": "life_improvement",
        "domain": domain,
        "goal": normalized_goal,
        "tasks": tasks,
        "measurement": {
            "metric": normalized_metric,
            "baseline": start,
            "target": finish,
            "direction": direction,
            "review_interval_days": review_interval_days,
        },
        "execution_policy": {
            "mode": "user_led",
            "assistant_may_plan_and_track_only": True,
            "requires_user_confirmation_for_each_personal_action": True,
            "no_autonomous_external_actions": True,
        },
        "safety_boundaries": [
            "Do not diagnose, prescribe, or replace qualified professional advice.",
            "Do not initiate purchases, transfers, investments, messages, or account changes.",
            "Do not infer private goals or invent progress observations.",
            "Pause and ask the user before any consequential or externally visible action.",
        ],
    }


def evaluate_life_progress(mission: dict, current_value: int | float) -> dict:
    """Compare one user-supplied observation with the plan's numeric baseline and target."""
    if not isinstance(mission, dict) or mission.get("kind") != "life_improvement":
        raise LifeImprovementError("a life-improvement mission is required.")
    measurement = mission.get("measurement")
    if not isinstance(measurement, dict):
        raise LifeImprovementError("mission measurement is missing.")
    baseline = _number(measurement.get("baseline"), "baseline")
    target = _number(measurement.get("target"), "target")
    current = _number(current_value, "current_value")
    direction = measurement.get("direction")
    if (direction == "increase" and target > baseline
            or direction == "decrease" and target < baseline):
        pass
    else:
        raise LifeImprovementError("mission measurement direction or range is invalid.")
    interval = measurement.get("review_interval_days")
    if not isinstance(interval, int) or isinstance(interval, bool) or not 1 <= interval <= MAX_REVIEW_DAYS:
        raise LifeImprovementError("mission review interval is invalid.")
    fraction = (current - baseline) / (target - baseline)
    if fraction >= 1:
        status = "target_reached"
    elif fraction > 0:
        status = "progressing"
    elif fraction < 0:
        status = "regressed"
    else:
        status = "no_progress"
    return {
        "mission_id": mission.get("mission_id"),
        "status": status,
        "baseline": baseline,
        "current": current,
        "target": target,
        "progress_fraction": round(fraction, 4),
        "evidence_source": "user_supplied_observation",
        "causality_claimed": False,
        "next_review_interval_days": interval,
    }
