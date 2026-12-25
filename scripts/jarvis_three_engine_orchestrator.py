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
    revision = result.get("revision")
    changed_files = result.get("changed_files")
    attempt_id = result.get("validation_attempt_id")
    receipt_digest = result.get("validation_receipt_sha256")
    workspace_digest = result.get("validation_workspace_digest")
    validated_file_digests = result.get("validation_file_sha256")
    file_digest_binding = (
        isinstance(changed_files, list)
        and all(isinstance(item, str) and item for item in changed_files)
        and len(changed_files) == len(set(changed_files))
        and isinstance(validated_file_digests, dict)
        and set(validated_file_digests) == set(changed_files)
        and all(isinstance(digest, str) and len(digest) == 64
                and all(char in "0123456789abcdef" for char in digest)
                for digest in validated_file_digests.values())
    )
    passed = (
        result.get("ok") is True
        and status == "completed"
        and isinstance(revision, str)
        and len(revision) == 40
        and all(char in "0123456789abcdef" for char in revision)
        and isinstance(changed_files, list)
        and bool(changed_files)
        and file_digest_binding
        and isinstance(attempt_id, str)
        and 1 <= len(attempt_id) <= 64
        and isinstance(receipt_digest, str)
        and len(receipt_digest) == 64
        and all(char in "0123456789abcdef" for char in receipt_digest)
        and isinstance(workspace_digest, str)
        and len(workspace_digest) == 64
        and all(char in "0123456789abcdef" for char in workspace_digest)
    )
    if result.get("ok") is True and status == "completed" and not passed:
        # A specialist's self-reported completion is not an accepted result.
        # Without the independent supervisor receipt and workspace binding,
        # propagate a blocked state so the continuous loop cannot count growth.
        result["ok"] = False
        result["status"] = "blocked"
        result["error"] = (
            "Executor reported completion without a verified supervisor receipt, workspace digest, "
            "and exact per-file content bindings."
        )
        result["evidence"] = "Fail-closed: the self-reported completion was rejected; no verified improvement or capability growth was recorded."
        status = "blocked"

    candidate = result.get("capability_candidate")
    candidate_record = None
    candidate_error = None
    if candidate is not None and not passed:
        candidate_state = "candidate_blocked_unverified_execution"
        candidate_error = "Candidate packaging requires a changed revision and verified supervisor receipt."
    elif candidate is not None:
        if not isinstance(candidate, dict):
            raise ThreeEngineOrchestrationError("Capability candidate metadata must be an object.")
        executor_workspace = result.get("workspace")
        candidate_workspace = candidate.get("workspace")
        validated_files = result.get("changed_files")
        candidate_files = candidate.get("changed_files")
        file_binding_matches = (
            isinstance(validated_files, list)
            and all(isinstance(item, str) and item for item in validated_files)
            and len(validated_files) == len(set(validated_files))
            and isinstance(candidate_files, list)
            and all(isinstance(item, str) and item for item in candidate_files)
            and len(candidate_files) == len(set(candidate_files))
            and sorted(candidate_files) == sorted(validated_files)
            and file_digest_binding
        )
        if (not isinstance(executor_workspace, str) or not executor_workspace
                or not isinstance(candidate_workspace, str)
                or candidate_workspace != executor_workspace or not file_binding_matches):
            # A capability artifact must come from the exact workspace and file
            # manifest covered by the independently verified execution result.
            # A passing receipt for one patch must never qualify a different bundle.
            candidate_error = (
                "Capability candidate workspace and file manifest must exactly match "
                "the independently validated executor workspace and changed-file set."
            )
            candidate_state = "candidate_blocked_unbound_to_validation"
        else:
            try:
                candidate_record = capability_engine.package_candidate(
                    gap["gap_id"],
                    manifest=candidate.get("manifest"),
                    workspace=candidate_workspace,
                    changed_files=candidate_files,
                    expected_file_digests=validated_file_digests,
                )
                candidate_state = "candidate_proposed"
            except Exception as exc:
                # Preserve the successful execution proof separately from a failed
                # capability artifact packaging attempt.
                candidate_error = str(exc)[:500]
                candidate_state = "candidate_packaging_blocked"
    else:
        candidate_state = "awaiting_implementation_artifact"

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
        },
        "self_improvement": {
            "status": status,
            "validated_execution": passed,
            "revision": result.get("revision"),
            "validation_attempt_id": result.get("validation_attempt_id"),
            "validation_receipt_sha256": result.get("validation_receipt_sha256"),
            "validation_workspace_digest": result.get("validation_workspace_digest"),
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
