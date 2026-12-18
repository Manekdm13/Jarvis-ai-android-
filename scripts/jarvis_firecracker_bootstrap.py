"""Fail-closed bootstrap for the owner-approved Firecracker validation path."""
from __future__ import annotations

from typing import Any, Callable

from sandbox.firecracker_host.ledger import LedgerBoundBackend
from sandbox.firecracker_host.output_quarantine import OutputQuarantiner
from sandbox.firecracker_host.supervisor import AttemptSupervisor
from sandbox.firecracker_host.workspace_adapter import SupervisorWorkspaceAdapter
from sandbox.firecracker_host.workspace_request_builder import OwnerApprovedWorkspaceRequestBuilder


class FirecrackerBootstrapError(RuntimeError):
    """The host supervisor cannot safely be installed into JARVIS validation."""


def configure_firecracker_validation(
    *,
    supervisor: AttemptSupervisor,
    attempt_ledger: Any,
    output_quarantiner: OutputQuarantiner,
    expected_owner_id: str,
    expected_signing_key_id: str,
    signature_verifier: Callable[[bytes, str, str], bool],
    configure_executor: Callable[[Callable[..., dict]], None] | None = None,
    now_ms: Callable[[], int] | None = None,
    _allow_test_backend_for_test: bool = False,
) -> SupervisorWorkspaceAdapter:
    """Install one supervisor adapter only when every trust dependency is shared.

    The supplied supervisor must wrap the exact approval ledger used by the
    request builder, and its host backend must use the same immutable output
    quarantine instance used by the workspace evidence decoder.
    """
    if not isinstance(supervisor, AttemptSupervisor):
        raise FirecrackerBootstrapError("A concrete AttemptSupervisor is required.")
    ledger_bound = getattr(supervisor, "_backend", None)
    if not isinstance(ledger_bound, LedgerBoundBackend):
        raise FirecrackerBootstrapError("Supervisor must use the durable one-time LedgerBoundBackend.")
    if getattr(ledger_bound, "_ledger", None) is not attempt_ledger:
        raise FirecrackerBootstrapError("Request builder and supervisor must share the exact attempt ledger.")
    host_backend = getattr(ledger_bound, "_backend", None)
    if _allow_test_backend_for_test is not True:
        from sandbox.firecracker_host.host_backend import FirecrackerHostBackend
        from sandbox.firecracker_host.ledger import AttemptLedger
        if not isinstance(host_backend, FirecrackerHostBackend):
            raise FirecrackerBootstrapError("Production bootstrap requires the concrete FirecrackerHostBackend; fake or injected test backends are forbidden.")
        if not isinstance(attempt_ledger, AttemptLedger):
            raise FirecrackerBootstrapError("Production bootstrap requires the durable SQLite AttemptLedger.")
        if not isinstance(output_quarantiner, OutputQuarantiner):
            raise FirecrackerBootstrapError("Production bootstrap requires the immutable host OutputQuarantiner.")
        unresolved = attempt_ledger.list_unresolved_attempts()
        if unresolved:
            identities = ", ".join(
                f"{item['attempt_id']}:{item['state']}" for item in unresolved[:8]
            )
            raise FirecrackerBootstrapError(
                "Production host startup is blocked by unresolved prior attempts; "
                "administrator recovery and independent teardown proof are required: " + identities
            )
    if getattr(host_backend, "output_quarantiner", None) is not output_quarantiner:
        raise FirecrackerBootstrapError("Supervisor and workspace decoder must share one output quarantine.")
    if not callable(getattr(output_quarantiner, "decode_for_workspace", None)):
        raise FirecrackerBootstrapError("A verified quarantined-output decoder is mandatory.")
    for name in ("credential_releaser", "teardown_observer", "receipt_signer", "receipt_verifier"):
        if not callable(getattr(host_backend, name, None)):
            raise FirecrackerBootstrapError("Host backend is missing a mandatory trust dependency: " + name)

    request_builder = OwnerApprovedWorkspaceRequestBuilder(
        ledger=attempt_ledger,
        expected_owner_id=expected_owner_id,
        expected_signing_key_id=expected_signing_key_id,
        signature_verifier=signature_verifier,
        now_ms=now_ms,
    )
    adapter = SupervisorWorkspaceAdapter(
        supervisor=supervisor,
        request_builder=request_builder,
        output_decoder=output_quarantiner.decode_for_workspace,
    )
    if configure_executor is None:
        try:
            from scripts.jarvis_self_improvement_workspace import configure_secure_validation_executor
        except ImportError:
            try:
                from jarvis_self_improvement_workspace import configure_secure_validation_executor
            except ImportError as exc:
                raise FirecrackerBootstrapError("JARVIS workspace validation hook is unavailable.") from exc
        configure_executor = configure_secure_validation_executor
    configure_executor(adapter)
    return adapter
