"""Fail-closed hand-off coordinator for JARVIS's three engineering engines.

The evaluator selects work, capability growth records the capability gap, and
the self-improvement executor attempts the implementation. Artifact binding,
trusted sandbox attestation, owner approval, and permission grants remain
separate gates; this coordinator never fabricates any of them.
"""
from __future__ import annotations

from typing import Callable


class ThreeEngineOrchestrationError(RuntimeError):
    """A three-engine hand-off was malformed or unsafe."""


def execute_evaluated_cycle(
    decision: dict,
    capability_engine,
    executor: Callable[[], dict],
) -> dict:
    """Record the evaluator's gap before dispatching one bounded implementation.

    The executor is supplied by the existing isolated self-improvement runner.
    A capability remains an identified gap until a real digest-pinned artifact
    and trusted validation/approval evidence are supplied by their authorities.
    """
    if not isinstance(decision, dict) or not callable(executor):
        raise ThreeEngineOrchestrationError("A decision and specialist executor are required.")
    gap = capability_engine.identify_gap(decision)
    if not isinstance(gap, dict) or gap.get("status") != "identified":
        raise ThreeEngineOrchestrationError("Capability growth did not persist the evaluator gap.")

    result = executor()
    if not isinstance(result, dict):
        raise ThreeEngineOrchestrationError("Self-improvement executor returned no structured result.")

    status = str(result.get("status") or "unknown")
    passed = result.get("ok") is True and status in ("completed", "no_change")
    candidate = result.get("capability_candidate")
    candidate_record = None
    candidate_error = None
    if candidate is not None:
        if not isinstance(candidate, dict):
            raise ThreeEngineOrchestrationError("Capability candidate metadata must be an object.")
        try:
            candidate_record = capability_engine.package_candidate(
                gap["gap_id"],
                manifest=candidate.get("manifest"),
                workspace=candidate.get("workspace"),
                changed_files=candidate.get("changed_files"),
            )
            candidate_state = "candidate_proposed"
        except Exception as exc:
            # Do not silently claim capability growth when artifact packaging
            # or digest binding fails. Preserve the successful code-validation
            # result separately so the failure remains diagnosable.
            candidate_error = str(exc)[:500]
            candidate_state = "candidate_packaging_blocked"
    else:
        candidate_state = "awaiting_implementation_artifact"

    execution_record = capability_engine.record_execution_outcome(
        gap["gap_id"],
        evaluation_id=decision["evaluation_id"],
        execution=result,
        candidate_state=candidate_state,
    )
    execution_history = execution_record.get("execution_history", [])
    execution_record_id = execution_history[-1]["event_id"] if execution_history else None

    handoffs = {
        "evaluation": {
            "evaluation_id": decision["evaluation_id"],
            "decision_type": decision["decision_type"],
            "target_id": gap["target_id"],
        },
        "capability_growth": {
            "gap_id": gap["gap_id"],
            "status": gap["status"],
            "candidate_state": candidate_state,
            "capability_name": candidate_record["capability"]["name"] if candidate_record else None,
            "artifact_sha256": candidate_record["capability"]["artifact_sha256"] if candidate_record else None,
            "candidate_error": candidate_error,
            "permissions_granted": False,
            "next_gate": (
                "independent_research_and_trusted_sandbox_attestation"
                if candidate_record else "digest_pinned_artifact_and_trusted_sandbox_attestation"
            ),
            "execution_evidence_record_id": execution_record_id,
            "execution_evidence_count": len(execution_history),
        },
        "self_improvement": {
            "status": status,
            "validated_execution": passed,
            "revision": result.get("revision"),
        },
    }
    return {
        **result,
        "engine_handoffs": handoffs,
        "evidence": (
            str(result.get("evidence") or "")
            + " Three-engine hand-off recorded: evaluator decision persisted as a capability gap before isolated execution. "
            + "No capability was promoted and no permission was granted."
        ).strip(),
    }
