"""Fail-closed bootstrap for the owner-approved Firecracker validation path."""
from __future__ import annotations

from typing import Any, Callable

from sandbox.firecracker_host.ledger import LedgerBoundBackend
from sandbox.firecracker_host.owner_signature import (
    OwnerSignatureError,
    load_pinned_owner_signature_verifier,
)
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
    expected_owner_id: str | None = None,
    expected_signing_key_id: str | None = None,
    signature_verifier: Callable[[bytes, str, str], bool] | None = None,
    owner_key_config_path: str | None = None,
    configure_executor: Callable[[Callable[..., dict]], None] | None = None,
    now_ms: Callable[[], int] | None = None,
) -> SupervisorWorkspaceAdapter:
    """Install one supervisor adapter only when every trust dependency is shared.

    The supplied supervisor must wrap the exact approval ledger used by the
    request builder, and its host backend must use the same immutable output
    quarantine instance used by the workspace evidence decoder.
    """
    if owner_key_config_path is not None:
        if signature_verifier is not None:
            raise FirecrackerBootstrapError(
                "Choose either the root-pinned owner-key config or an injected verifier, not both."
            )
        try:
            pinned_owner_verifier = load_pinned_owner_signature_verifier(owner_key_config_path)
        except OwnerSignatureError as exc:
            raise FirecrackerBootstrapError("Root-pinned Android owner-key configuration was rejected.") from exc
        if (expected_owner_id is not None and expected_owner_id != pinned_owner_verifier.owner_id
                or expected_signing_key_id is not None
                and expected_signing_key_id != pinned_owner_verifier.signing_key_id):
            raise FirecrackerBootstrapError(
                "Explicit owner identity does not match the root-pinned Android public key."
            )
        expected_owner_id = pinned_owner_verifier.owner_id
        expected_signing_key_id = pinned_owner_verifier.signing_key_id
        signature_verifier = pinned_owner_verifier

    if (not isinstance(expected_owner_id, str) or not expected_owner_id
            or not isinstance(expected_signing_key_id, str) or not expected_signing_key_id
            or not callable(signature_verifier)):
        raise FirecrackerBootstrapError(
            "A pinned owner ID, signing-key ID, and cryptographic signature verifier are mandatory."
        )
    if not isinstance(supervisor, AttemptSupervisor):
        raise FirecrackerBootstrapError("A concrete AttemptSupervisor is required.")
    ledger_bound = getattr(supervisor, "_backend", None)
    if not isinstance(ledger_bound, LedgerBoundBackend):
        raise FirecrackerBootstrapError("Supervisor must use the durable one-time LedgerBoundBackend.")
    if getattr(ledger_bound, "_ledger", None) is not attempt_ledger:
        raise FirecrackerBootstrapError("Request builder and supervisor must share the exact attempt ledger.")
    host_backend = getattr(ledger_bound, "_backend", None)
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
