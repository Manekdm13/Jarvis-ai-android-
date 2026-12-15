"""Durable, atomic attempt claims and lifecycle state for the host supervisor.

This is a persistence primitive, not an approval verifier or isolation backend.
Only a trusted host service may call register_approved_attempt, and it must
verify the owner's detached approval signature and scope before doing so.
"""
from __future__ import annotations

import hashlib
import os
import sqlite3
import stat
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
"""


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

    def close(self) -> None:
        self._db.close()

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

    def get_state(self, attempt_id: str) -> str | None:
        row = self._db.execute(
            "SELECT state FROM approved_attempts WHERE attempt_id=?", (attempt_id,)
        ).fetchone()
        return row[0] if row else None
