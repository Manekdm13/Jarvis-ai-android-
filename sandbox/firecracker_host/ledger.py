"""Durable, atomic attempt claims and lifecycle state for the host supervisor.

This is a persistence primitive, not an approval verifier or isolation backend.
Only a trusted host service may call register_approved_attempt, and it must
verify the owner's detached approval signature and scope before doing so.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import stat
import threading
from functools import wraps
from pathlib import Path
from typing import Any

from .supervisor import AttemptState, SupervisorError, _ALLOWED


class LedgerError(RuntimeError):
    """A durable attempt claim or state transition was rejected."""


_SCHEMA = """
CREATE TABLE IF NOT EXISTS approved_attempts (
    attempt_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    approval_scope_digest TEXT NOT NULL,
    fencing_token_hash TEXT NOT NULL UNIQUE,
    workspace_digest TEXT NOT NULL,
    state TEXT NOT NULL,
    created_at_ms INTEGER NOT NULL,
    updated_at_ms INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS approved_attempts_task_idx
    ON approved_attempts(task_id, created_at_ms);
CREATE TABLE IF NOT EXISTS pending_guest_revocations (
    attempt_id TEXT PRIMARY KEY REFERENCES approved_attempts(attempt_id) ON DELETE RESTRICT,
    workspace_digest TEXT NOT NULL,
    revocation_state TEXT NOT NULL CHECK (revocation_state IN ('issuing', 'revoking')),
    certificate_pem BLOB,
    certificate_sha256 TEXT,
    created_at_ms INTEGER NOT NULL,
    CHECK (
        (revocation_state = 'issuing' AND certificate_pem IS NULL AND certificate_sha256 IS NULL)
        OR
        (revocation_state = 'revoking' AND certificate_pem IS NOT NULL AND certificate_sha256 IS NOT NULL)
    )
);
"""


def _serialized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)
    return wrapped


def _token_hash(token: str) -> str:
    if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
        raise LedgerError("Fencing token length is invalid.")
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


class AttemptLedger:
    """SQLite-backed one-time fencing and compare-and-swap state ledger.

    The database must live on a dedicated host-local filesystem inside a
    root-owned 0700 directory. The class refuses symlinks and unsafe directory
    ownership/modes. SQLite transactions serialize concurrent claims.
    """

    def __init__(self, database_path: str, *, clock_ms: Any):
        path = Path(database_path)
        if not path.is_absolute() or path.name in ("", ".", ".."):
            raise LedgerError("Ledger path must be an absolute file path.")
        parent = path.parent
        try:
            parent_stat = parent.stat(follow_symlinks=False)
        except OSError as exc:
            raise LedgerError("Ledger parent directory must already exist.") from exc
        if not stat.S_ISDIR(parent_stat.st_mode) or stat.S_ISLNK(parent_stat.st_mode):
            raise LedgerError("Ledger parent must be a real directory, not a symlink.")
        if parent_stat.st_uid != os.geteuid() or stat.S_IMODE(parent_stat.st_mode) & 0o077:
            raise LedgerError("Ledger parent must be owned by the service uid and mode 0700.")
        try:
            database_stat = path.lstat()
        except FileNotFoundError:
            database_stat = None
        except OSError as exc:
            raise LedgerError("Could not inspect ledger database path.") from exc
        if database_stat is not None and (
            stat.S_ISLNK(database_stat.st_mode) or not stat.S_ISREG(database_stat.st_mode)
        ):
            raise LedgerError("Ledger database must be a regular non-symlink file.")
        self._path = str(path)
        self._clock_ms = clock_ms
        self._lock = threading.RLock()
        try:
            self._db = sqlite3.connect(
                self._path, timeout=10, isolation_level=None,
                check_same_thread=False,
            )
            os.chmod(self._path, 0o600)
            self._db.execute("PRAGMA journal_mode=DELETE")
            self._db.execute("PRAGMA synchronous=FULL")
            self._db.execute("PRAGMA foreign_keys=ON")
            self._db.executescript(_SCHEMA)
        except (OSError, sqlite3.Error) as exc:
            raise LedgerError("Could not initialize the durable attempt ledger.") from exc

    @_serialized
    def close(self) -> None:
        if self._db is not None:
            self._db.close()
            self._db = None

    @_serialized
    def register_verified_approval(
        self,
        *,
        attempt_id: str,
        task_id: str,
        approval_scope_digest: str,
        fencing_token: str,
        workspace_digest: str,
    ) -> None:
        """Persist an already-cryptographically-verified, exact-scope approval.

        Signature verification is deliberately outside this storage primitive.
        The trusted caller must verify owner identity, approval signature,
        allowed paths, command profile, limits, expiry, and all digests first.
        """
        for name, value in (
            ("attempt_id", attempt_id), ("task_id", task_id),
            ("approval_scope_digest", approval_scope_digest),
            ("workspace_digest", workspace_digest),
        ):
            if not isinstance(value, str) or not value or len(value) > 128:
                raise LedgerError(name + " is invalid.")
        token_digest = _token_hash(fencing_token)
        now = self._clock_ms()
        if isinstance(now, bool) or not isinstance(now, int) or now < 0:
            raise LedgerError("Trusted host clock returned an invalid timestamp.")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            self._db.execute(
                """INSERT INTO approved_attempts
                   (attempt_id, task_id, approval_scope_digest, fencing_token_hash,
                    workspace_digest, state, created_at_ms, updated_at_ms)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (attempt_id, task_id, approval_scope_digest, token_digest,
                 workspace_digest, AttemptState.RECEIVED.value, now, now),
            )
            self._db.execute("COMMIT")
        except sqlite3.IntegrityError as exc:
            self._db.execute("ROLLBACK")
            raise LedgerError("Approval replay: attempt or fencing token was already registered.") from exc
        except sqlite3.Error as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise LedgerError("Could not durably register approval.") from exc

    @_serialized
    def claim_attempt(
        self,
        *,
        attempt_id: str,
        task_id: str,
        approval_scope_digest: str,
        fencing_token: str,
        workspace_digest: str,
    ) -> None:
        """Atomically consume the one-time fence for the exact approved attempt."""
        token_digest = _token_hash(fencing_token)
        now = self._clock_ms()
        try:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                """SELECT task_id, approval_scope_digest, workspace_digest, state
                   FROM approved_attempts
                   WHERE attempt_id=? AND fencing_token_hash=?""",
                (attempt_id, token_digest),
            ).fetchone()
            if row is None or row[:3] != (task_id, approval_scope_digest, workspace_digest):
                raise LedgerError("No exact persisted approval matches this attempt.")
            if row[3] != AttemptState.RECEIVED.value:
                raise LedgerError("Attempt approval was already consumed or is not claimable.")
            changed = self._db.execute(
                """UPDATE approved_attempts
                   SET state=?, updated_at_ms=?
                   WHERE attempt_id=? AND state=?""",
                (AttemptState.CLAIMED.value, now, attempt_id, AttemptState.RECEIVED.value),
            ).rowcount
            if changed != 1:
                raise LedgerError("Concurrent attempt claim lost its compare-and-swap.")
            self._db.execute("COMMIT")
        except LedgerError:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise LedgerError("Could not atomically claim attempt.") from exc

    @_serialized
    def transition(self, attempt_id: str, expected: AttemptState, target: AttemptState) -> None:
        """Persist one legal lifecycle transition using compare-and-swap."""
        if target not in _ALLOWED[expected]:
            raise LedgerError("Illegal lifecycle transition.")
        now = self._clock_ms()
        try:
            changed = self._db.execute(
                """UPDATE approved_attempts SET state=?, updated_at_ms=?
                   WHERE attempt_id=? AND state=?""",
                (target.value, now, attempt_id, expected.value),
            ).rowcount
            if changed != 1:
                raise LedgerError("Attempt state changed or attempt is unknown.")
        except sqlite3.Error as exc:
            raise LedgerError("Could not persist attempt state transition.") from exc

    @_serialized
    def quarantine(self, attempt_id: str) -> None:
        """Make an attempt permanently non-resumable after uncertain failure."""
        now = self._clock_ms()
        try:
            changed = self._db.execute(
                """UPDATE approved_attempts SET state=?, updated_at_ms=?
                   WHERE attempt_id=? AND state NOT IN (?, ?)""",
                (AttemptState.QUARANTINED.value, now, attempt_id,
                 AttemptState.VERIFIED.value, AttemptState.QUARANTINED.value),
            ).rowcount
            if changed != 1:
                raise LedgerError("Unknown or terminal attempt cannot be quarantined.")
        except sqlite3.Error as exc:
            raise LedgerError("Could not persist quarantine state.") from exc

    @_serialized
    def begin_guest_revocation(self, attempt_id: str, workspace_digest: str) -> None:
        """Persist issuance intent before calling the external certificate authority.

        The issuer must be idempotent by attempt_id: after a crash with this row
        still in 'issuing', startup recovery calls it again to retrieve the same
        certificate, then revokes it. This closes the CA-commit/host-response-loss
        window without persisting private key material.
        """
        if not isinstance(attempt_id, str) or not 1 <= len(attempt_id) <= 128:
            raise LedgerError("Guest revocation attempt identity is invalid.")
        if (not isinstance(workspace_digest, str) or len(workspace_digest) != 64
                or any(ch not in "0123456789abcdef" for ch in workspace_digest)):
            raise LedgerError("Guest revocation workspace digest is invalid.")
        now = self._clock_ms()
        if isinstance(now, bool) or not isinstance(now, int) or now < 0:
            raise LedgerError("Trusted host clock returned an invalid timestamp.")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            attempt = self._db.execute(
                "SELECT workspace_digest, state FROM approved_attempts WHERE attempt_id=?",
                (attempt_id,),
            ).fetchone()
            if attempt is None or attempt[0] != workspace_digest:
                raise LedgerError("No exact persisted attempt matches the guest revocation workspace.")
            if attempt[1] not in (
                AttemptState.CLAIMED.value,
                AttemptState.STAGED.value,
                AttemptState.CONFINED.value,
                AttemptState.RUNNING.value,
            ):
                raise LedgerError("Guest certificate issuance may begin only during an active attempt.")
            existing = self._db.execute(
                """SELECT workspace_digest, revocation_state
                   FROM pending_guest_revocations WHERE attempt_id=?""",
                (attempt_id,),
            ).fetchone()
            if existing is not None:
                if existing[0] != workspace_digest:
                    raise LedgerError("Pending guest revocation workspace mismatch.")
                if existing[1] == "issuing":
                    self._db.execute("COMMIT")
                    return
                raise LedgerError("Attempt already has a certificate pending revocation.")
            self._db.execute(
                """INSERT INTO pending_guest_revocations
                   (attempt_id, workspace_digest, revocation_state,
                    certificate_pem, certificate_sha256, created_at_ms)
                   VALUES (?, ?, 'issuing', NULL, NULL, ?)""",
                (attempt_id, workspace_digest, now),
            )
            self._db.execute("COMMIT")
        except LedgerError:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise LedgerError("Could not persist guest certificate issuance intent.") from exc

    @_serialized
    def record_pending_guest_revocation(
        self,
        attempt_id: str,
        workspace_digest: str,
        certificate_pem: bytes,
    ) -> None:
        """Attach public certificate bytes to a durable issuance intent."""
        if not isinstance(attempt_id, str) or not 1 <= len(attempt_id) <= 128:
            raise LedgerError("Guest revocation attempt identity is invalid.")
        if (not isinstance(workspace_digest, str) or len(workspace_digest) != 64
                or any(ch not in "0123456789abcdef" for ch in workspace_digest)):
            raise LedgerError("Guest revocation workspace digest is invalid.")
        if (not isinstance(certificate_pem, bytes) or
                not 1 <= len(certificate_pem) <= 64 * 1024 or b"\x00" in certificate_pem or
                not certificate_pem.lstrip().startswith(b"-----BEGIN CERTIFICATE-----") or
                b"-----END CERTIFICATE-----" not in certificate_pem):
            raise LedgerError("Guest revocation certificate must be bounded PEM certificate bytes.")
        certificate_sha256 = hashlib.sha256(certificate_pem).hexdigest()
        now = self._clock_ms()
        if isinstance(now, bool) or not isinstance(now, int) or now < 0:
            raise LedgerError("Trusted host clock returned an invalid timestamp.")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                """SELECT workspace_digest, revocation_state, certificate_pem, certificate_sha256
                   FROM pending_guest_revocations WHERE attempt_id=?""",
                (attempt_id,),
            ).fetchone()
            if row is None or row[0] != workspace_digest:
                raise LedgerError("No matching durable guest certificate issuance intent exists.")
            if row[1] == "revoking":
                same_record = (
                    bytes(row[2]) == certificate_pem
                    and hmac.compare_digest(row[3], certificate_sha256)
                )
                if not same_record:
                    raise LedgerError("Attempt already has different pending guest revocation material.")
                self._db.execute("COMMIT")
                return
            if row[1] != "issuing":
                raise LedgerError("Guest certificate issuance state is invalid.")
            changed = self._db.execute(
                """UPDATE pending_guest_revocations
                   SET revocation_state='revoking', certificate_pem=?, certificate_sha256=?, created_at_ms=?
                   WHERE attempt_id=? AND workspace_digest=? AND revocation_state='issuing'""",
                (sqlite3.Binary(certificate_pem), certificate_sha256, now, attempt_id, workspace_digest),
            ).rowcount
            if changed != 1:
                raise LedgerError("Guest certificate issuance intent changed concurrently.")
            self._db.execute("COMMIT")
        except LedgerError:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise LedgerError("Could not persist pending guest certificate revocation.") from exc

    @_serialized
    def get_pending_guest_revocation(self, attempt_id: str, workspace_digest: str) -> bytes | None:
        """Load a certificate only after its issuance intent has reached revoking."""
        try:
            row = self._db.execute(
                """SELECT workspace_digest, revocation_state, certificate_pem, certificate_sha256
                   FROM pending_guest_revocations WHERE attempt_id=?""",
                (attempt_id,),
            ).fetchone()
        except sqlite3.Error as exc:
            raise LedgerError("Could not read pending guest certificate revocation.") from exc
        if row is None:
            return None
        if row[0] != workspace_digest:
            raise LedgerError("Pending guest certificate revocation workspace mismatch.")
        if row[1] == "issuing":
            raise LedgerError("Guest certificate issuance is not complete; startup reconciliation is required.")
        if row[1] != "revoking" or row[2] is None or row[3] is None:
            raise LedgerError("Pending guest certificate revocation state is malformed.")
        certificate = bytes(row[2])
        actual_digest = hashlib.sha256(certificate).hexdigest()
        if not hmac.compare_digest(row[3], actual_digest):
            raise LedgerError("Pending guest certificate revocation digest is corrupt.")
        if (not 1 <= len(certificate) <= 64 * 1024 or b"\x00" in certificate
                or not certificate.lstrip().startswith(b"-----BEGIN CERTIFICATE-----")
                or b"-----END CERTIFICATE-----" not in certificate):
            raise LedgerError("Pending guest certificate revocation PEM is malformed.")
        return certificate

    @_serialized
    def list_pending_guest_revocations(self) -> list[dict[str, str | None]]:
        """List pending intent identities without returning certificate contents."""
        try:
            rows = self._db.execute(
                """SELECT attempt_id, workspace_digest, revocation_state, certificate_sha256
                   FROM pending_guest_revocations ORDER BY created_at_ms, attempt_id"""
            ).fetchall()
        except sqlite3.Error as exc:
            raise LedgerError("Could not list pending guest certificate revocations.") from exc
        return [
            {
                "attempt_id": row[0],
                "workspace_digest": row[1],
                "revocation_state": row[2],
                "certificate_sha256": row[3],
            }
            for row in rows
        ]

    @_serialized
    def clear_pending_guest_revocation(
        self,
        attempt_id: str,
        workspace_digest: str,
        certificate_sha256: str,
    ) -> None:
        """Clear only the exact durable record after the trusted CA revoker succeeds."""
        if (not isinstance(certificate_sha256, str) or len(certificate_sha256) != 64
                or any(ch not in "0123456789abcdef" for ch in certificate_sha256)):
            raise LedgerError("Guest revocation certificate digest is invalid.")
        try:
            self._db.execute("BEGIN IMMEDIATE")
            row = self._db.execute(
                """SELECT workspace_digest, revocation_state, certificate_sha256
                   FROM pending_guest_revocations WHERE attempt_id=?""",
                (attempt_id,),
            ).fetchone()
            if row is None or row[0] != workspace_digest:
                raise LedgerError("Pending guest revocation record is missing or workspace-mismatched.")
            if row[1] != "revoking" or row[2] is None:
                raise LedgerError("Pending guest revocation has no issued certificate to clear.")
            if not hmac.compare_digest(row[2], certificate_sha256):
                raise LedgerError("Pending guest revocation certificate digest mismatch.")
            changed = self._db.execute(
                "DELETE FROM pending_guest_revocations WHERE attempt_id=?",
                (attempt_id,),
            ).rowcount
            if changed != 1:
                raise LedgerError("Pending guest revocation record changed concurrently.")
            self._db.execute("COMMIT")
        except LedgerError:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise
        except sqlite3.Error as exc:
            if self._db.in_transaction:
                self._db.execute("ROLLBACK")
            raise LedgerError("Could not durably clear guest certificate revocation.") from exc

    @_serialized
    def get_state(self, attempt_id: str) -> str | None:
        row = self._db.execute(
            "SELECT state FROM approved_attempts WHERE attempt_id=?", (attempt_id,)
        ).fetchone()
        return row[0] if row else None



class LedgerBoundBackend:
    """Persist supervisor transitions around a trusted host backend adapter.

    The wrapped backend must implement the HostBackend contract. This decorator
    atomically consumes the persisted approval/fencing token before any backend
    operation, persists each phase transition, and records terminal quarantine
    or verification. It does not provide the host isolation primitives itself.
    """

    def __init__(self, backend: Any, ledger: AttemptLedger):
        self._backend = backend
        self._ledger = ledger

    def __getattr__(self, name: str):
        return getattr(self._backend, name)

    def claim_attempt(self, request: Any) -> None:
        self._ledger.claim_attempt(
            attempt_id=request.attempt_id,
            task_id=request.task_id,
            approval_scope_digest=request.approval_scope_digest,
            fencing_token=request.fencing_token,
            workspace_digest=request.workspace_digest,
        )
        try:
            self._backend.claim_attempt(request)
        except Exception:
            # No guest resources are created during claim. Persist a terminal
            # quarantine so a partially accepted claim can never be replayed.
            self._ledger.quarantine(request.attempt_id)
            raise

    def stage_workspace(self, request: Any) -> str:
        staged = self._backend.stage_workspace(request)
        if staged:
            self._ledger.transition(request.attempt_id, AttemptState.CLAIMED, AttemptState.STAGED)
        return staged

    def create_resource_boundary(self, request: Any, staged_path: str) -> str:
        boundary = self._backend.create_resource_boundary(request, staged_path)
        if boundary:
            self._ledger.transition(request.attempt_id, AttemptState.STAGED, AttemptState.CONFINED)
        return boundary

    def launch_firecracker(self, request: Any, staged_path: str, boundary_id: str) -> str:
        vm_id = self._backend.launch_firecracker(request, staged_path, boundary_id)
        if vm_id:
            self._ledger.transition(request.attempt_id, AttemptState.CONFINED, AttemptState.RUNNING)
        return vm_id

    def quarantine_outputs(self, request: Any, output: dict[str, Any]) -> dict[str, Any]:
        quarantined = self._backend.quarantine_outputs(request, output)
        if isinstance(quarantined, dict):
            self._ledger.transition(
                request.attempt_id, AttemptState.RUNNING, AttemptState.OUTPUT_QUARANTINED
            )
        return quarantined

    def independently_observe_teardown(self, request: Any):
        evidence = self._backend.independently_observe_teardown(request)
        current_value = self._ledger.get_state(request.attempt_id)
        if current_value is None:
            raise LedgerError("Attempt disappeared from durable ledger during teardown.")
        current = AttemptState(current_value)
        if current not in (AttemptState.VERIFIED, AttemptState.QUARANTINED):
            self._ledger.transition(request.attempt_id, current, AttemptState.TEARDOWN_PENDING)
        return evidence

    def sign_execution_receipt(self, request: Any, output: dict[str, Any], evidence: Any):
        return self._backend.sign_execution_receipt(request, output, evidence)

    def verify_execution_receipt(self, request: Any, receipt: dict[str, Any]) -> bool:
        verified = self._backend.verify_execution_receipt(request, receipt)
        if verified is True:
            self._ledger.transition(
                request.attempt_id, AttemptState.TEARDOWN_PENDING, AttemptState.VERIFIED
            )
        return verified

    def quarantine_attempt(self, request: Any, reason: str) -> None:
        try:
            self._backend.quarantine_attempt(request, reason)
        finally:
            self._ledger.quarantine(request.attempt_id)
