#!/usr/bin/env python3
"""Canonical, dependency-aware execution roadmap for JARVIS's 21 specialists.

This is machine-readable planning data, not a claim that the specialists are complete.
The self-improvement engine can persist these tasks in the durable mission ledger,
then execute ready tasks incrementally with real tests and evidence.
"""
from __future__ import annotations

SPECIALIST_ROADMAP = (
    {
        "id": "tools", "title": "Implement Internet & Tools specialist",
        "depends_on": [],
        "acceptance": ["typed tool registry", "schema and authorization validation",
                       "timeouts, retries, idempotency and provenance", "integration tests"],
    },
    {
        "id": "brain", "title": "Implement AI Brain and conversational orchestration",
        "depends_on": ["tools"],
        "acceptance": ["intent and risk classification", "specialist routing",
                       "multi-domain planning", "provider fallback and regression tests"],
    },
    {
        "id": "memory", "title": "Implement Personal Memory and context retrieval",
        "depends_on": ["tools"],
        "acceptance": ["encrypted durable storage", "provenance and consent controls",
                       "correction/export/deletion", "privacy and retrieval tests"],
    },
    {
        "id": "research", "title": "Implement Research Lab with traceable sources",
        "depends_on": ["tools", "brain"],
        "acceptance": ["real retrieval integration", "source/date metadata",
                       "citation-grounded synthesis", "fabricated-citation tests"],
    },
    {
        "id": "command", "title": "Implement Command Centre health and mission visibility",
        "depends_on": ["brain", "memory"],
        "acceptance": ["live subsystem health", "durable mission status",
                       "stale/unavailable distinction", "truthfulness tests"],
    },
    {
        "id": "voice", "title": "Implement multilingual Voice Assistant",
        "depends_on": ["brain", "memory"],
        "acceptance": ["streaming speech lifecycle", "Urdu and English", "barge-in",
                       "wake-word privacy controls", "device battery and false-wake tests"],
    },
    {
        "id": "agent", "title": "Implement Autonomous Agent and durable task execution",
        "depends_on": ["brain", "memory", "tools"],
        "acceptance": ["dependency-aware task plans", "checkpoints and cancellation",
                       "process-death and reboot recovery", "bounded retry tests"],
    },
    {
        "id": "phone", "title": "Implement permission-aware Phone Control",
        "depends_on": ["agent", "tools"],
        "acceptance": ["Android action registry", "risk-tier approvals",
                       "text entry and supported UI workflows", "Redmi Note 13 4G tests"],
    },
    {
        "id": "communication", "title": "Implement Communication workflows",
        "depends_on": ["phone", "agent"],
        "acceptance": ["draft and preview", "recipient/channel verification",
                       "explicit send confirmation", "idempotency and delivery tests"],
    },
    {
        "id": "knowledge", "title": "Implement Knowledge Centre",
        "depends_on": ["research", "memory"],
        "acceptance": ["grounded knowledge retrieval", "provenance and uncertainty",
                       "concept links", "reference-set evaluations"],
    },
    {
        "id": "library", "title": "Implement Files & Gallery",
        "depends_on": ["memory", "tools"],
        "acceptance": ["permission-scoped file intake", "OCR/document parsing",
                       "page-level citations", "safe export and selection tests"],
    },
    {
        "id": "productivity", "title": "Implement Productivity and scheduling",
        "depends_on": ["agent", "tools", "voice"],
        "acceptance": ["durable tasks and reminders", "calendar/time-zone support",
                       "notification confirmation", "restart and recurrence tests"],
    },
    {
        "id": "security", "title": "Implement Security Centre",
        "depends_on": ["tools", "memory", "phone"],
        "acceptance": ["permission inventory", "secure-storage diagnostics",
                       "audit and secret redaction", "least-privilege tests"],
    },
    {
        "id": "finance", "title": "Implement Finance & Markets",
        "depends_on": ["research", "tools"],
        "acceptance": ["configured market data", "timestamp and delay indicators",
                       "transparent calculations", "missing-data and accuracy tests"],
    },
    {
        "id": "health", "title": "Implement Health & Medicine",
        "depends_on": ["research", "knowledge"],
        "acceptance": ["reputable evidence retrieval", "uncertainty and escalation",
                       "privacy and clinical-boundary tests"],
    },
    {
        "id": "fitness", "title": "Implement Fitness & Nutrition",
        "depends_on": ["health", "memory"],
        "acceptance": ["constraint-aware plans", "consented progress tracking",
                       "safety screening", "plan-quality evaluations"],
    },
    {
        "id": "food", "title": "Implement Food Science",
        "depends_on": ["research", "knowledge"],
        "acceptance": ["food processing and formulation workflows", "HACCP/CCP reasoning",
                       "quality calculations", "domain and safety tests"],
    },
    {
        "id": "education", "title": "Implement Education and adaptive tutoring",
        "depends_on": ["knowledge", "memory"],
        "acceptance": ["curriculum mapping", "adaptive lessons and quizzes",
                       "spaced review", "learning-outcome evaluations"],
    },
    {
        "id": "scholarships", "title": "Implement Scholarship Manager",
        "depends_on": ["research", "knowledge", "education"],
        "acceptance": ["official-source discovery", "eligibility and funding filters",
                       "deadline/document tracking", "ineligible-award exclusion tests"],
    },
    {
        "id": "developer", "title": "Implement Developer Studio",
        "depends_on": ["agent", "tools", "security"],
        "acceptance": [
            "repository architecture understanding and dependency-aware project inspection",
            "isolated multi-file code changes with scoped file and command permissions",
            "create complete website and Android/software projects from natural-language requirements",
            "edit and refactor existing repositories while preserving project conventions",
            "research unfamiliar frameworks, APIs, package versions, and platform constraints with source provenance",
            "bounded dependency installation and command/build/test/lint/typecheck execution in an isolated workspace",
            "automated evaluator checks requirements and runtime/build outcomes, not merely generated code",
            "diagnose failures and perform bounded repair/retest cycles without weakening tests or safeguards",
            "durable checkpoints, cancellation, restart recovery, changed-file manifests, and reproducible artifacts",
            "verified diff, test evidence, known limitations, and owner-approved deployment handoff",
            "hostile repository instruction, secret exfiltration, path traversal, command injection, and resource exhaustion tests",
        ],
    },
    {
        "id": "improvement", "title": "Implement continuous Self-Improvement",
        "depends_on": ["developer", "agent", "security", "command"],
        "acceptance": ["measure weakest system", "plan and execute specialist work",
                       "validate and repair incrementally", "durable resume and ongoing evaluations"],
    },
)


def build_specialist_tasks() -> list[dict]:
    """Return ledger-compatible tasks in topological order."""
    ids = [item["id"] for item in SPECIALIST_ROADMAP]
    if len(ids) != 21 or len(set(ids)) != 21:
        raise ValueError("The canonical specialist roadmap must contain exactly 21 unique IDs.")
    known, completed, tasks = set(ids), set(), []
    remaining = list(SPECIALIST_ROADMAP)
    while remaining:
        ready = next((item for item in remaining
                      if set(item["depends_on"]).issubset(completed)), None)
        if ready is None:
            raise ValueError("The specialist roadmap contains an unknown dependency or cycle.")
        if not set(ready["depends_on"]).issubset(known):
            raise ValueError("The specialist roadmap references an unknown specialist.")
        tasks.append({
            "id": ready["id"],
            # The durable ledger enforces a 300-character title. Keep the title
            # concise; the executor retrieves the full acceptance contract from
            # SPECIALIST_ROADMAP at execution time.
            "title": ready["title"][:300],
            "depends_on": list(ready["depends_on"]),
        })
        completed.add(ready["id"])
        remaining.remove(ready)
    return tasks


def build_mission_plan() -> dict:
    # Repository intelligence is a hard prerequisite: no specialist task may start
    # until JARVIS has safely indexed the codebase and mapped its architecture.
    tasks = [{
        "id": "repo_intelligence",
        "title": "Safely index repository architecture, modules, source files, and tests",
        "depends_on": [],
    }]
    for specialist in build_specialist_tasks():
        tasks.append({
            **specialist,
            "depends_on": list(dict.fromkeys(
                ["repo_intelligence", *specialist.get("depends_on", [])]
            )),
        })
    return {
        "goal": (
            "Build and continuously improve JARVIS as an autonomous personal AI system. "
            "Understand this roadmap, implement all 21 specialists as real tested capabilities, "
            "maintain them, and continue identifying and safely improving weaknesses afterward."
        ),
        "tasks": tasks,
        "specialist_count": 21,
        "completion_rule": (
            "A task is complete only when its real workflow, integrations, safety checks, "
            "automated evaluations, and relevant device acceptance tests pass with evidence."
        ),
    }
