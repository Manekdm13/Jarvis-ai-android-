"""Crash-persistent, cross-process Firecracker vsock CID reservations.

Reservations survive supervisor restarts. A CID is released only after the
independent teardown observer has returned qualified, verified evidence.
"""
from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path


class CidRegistryError(RuntimeError):
    """A durable guest-CID reservation could not be made safely."""


_ATTEMPT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MIN_CID = 3
_MAX_CID = 0xFFFFFFFF
_PROBE_LIMIT = 65536


class DurableGuestCidRegistry:
    """SQLite-backed CID lease store using an immediate write transaction."""

    def __init__(self, database_path: str):
        path = Path(database_path)
        if not path.is_absolute() or path.is_symlink():
            raise CidRegistryError("CID database path must be absolute and non-symlinked.")
        parent = path.parent
        if not parent.is_dir() or parent.is_symlink():
            raise CidRegistryError("CID database parent must be a pre-provisioned directory.")
        parent_info = parent.stat(follow_symlinks=False)
        if (not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != os.geteuid()
                or stat.S_IMODE(parent_info.st_mode) & 0o077):
            raise CidRegistryError("CID database directory must be owned by the service identity and mode 0700.")
        if path.exists():
            info = path.stat(follow_symlinks=False)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                    or stat.S_IMODE(info.st_mode) & 0o077):
                raise CidRegistryError("CID database must be a private regular file owned by the service identity.")
        else:
            try:
                fd = os.open(
                    path,
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0),
                    0o600,
                )
            except FileExistsError:
                # Concurrent service workers may initialize the same private
                # registry. The winner creates the inode; every loser must
                # independently re-check that exact inode before SQLite opens it.
                try:
                    info = path.stat(follow_symlinks=False)
                except OSError as exc:
                    raise CidRegistryError("Concurrent CID database creation could not be verified.") from exc
                if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid()
                        or stat.S_IMODE(info.st_mode) & 0o077):
                    raise CidRegistryError("Concurrent CID database is not a private service-owned regular file.")
            else:
                os.close(fd)
        self.path = path
        with self._connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS cid_reservations ("
                       "cid INTEGER PRIMARY KEY, attempt_id TEXT NOT NULL UNIQUE, "
                       "reserved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP)")

    @contextmanager
    def _connect(self):
        db = sqlite3.connect(str(self.path), timeout=10, isolation_level=None)
        try:
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("PRAGMA synchronous=FULL")
            yield db
        finally:
            db.close()

    @staticmethod
    def _validate_attempt(attempt_id: str) -> None:
        if not isinstance(attempt_id, str) or not _ATTEMPT.fullmatch(attempt_id):
            raise CidRegistryError("Attempt identity is invalid for a CID reservation.")

    def reserve(self, attempt_id: str) -> int:
        self._validate_attempt(attempt_id)
        start = _MIN_CID + int.from_bytes(hashlib.sha256(attempt_id.encode("ascii")).digest()[:4], "big") % (_MAX_CID - _MIN_CID + 1)
        with self._connect() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT cid FROM cid_reservations WHERE attempt_id=?", (attempt_id,)).fetchone():
                    raise CidRegistryError("Attempt already owns a durable guest CID reservation.")
                candidate = start
                for _ in range(_PROBE_LIMIT):
                    if db.execute("SELECT 1 FROM cid_reservations WHERE cid=?", (candidate,)).fetchone() is None:
                        db.execute("INSERT INTO cid_reservations(cid, attempt_id) VALUES (?, ?)", (candidate, attempt_id))
                        db.execute("COMMIT")
                        return candidate
                    candidate = _MIN_CID if candidate == _MAX_CID else candidate + 1
                raise CidRegistryError("CID reservation probe limit exhausted; refusing to reuse a CID.")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def release_after_verified_teardown(self, attempt_id: str, cid: int) -> None:
        self._validate_attempt(attempt_id)
        if isinstance(cid, bool) or not isinstance(cid, int) or not _MIN_CID <= cid <= _MAX_CID:
            raise CidRegistryError("Guest CID is invalid.")
        with self._connect() as db:
            try:
                db.execute("BEGIN IMMEDIATE")
                cursor = db.execute("DELETE FROM cid_reservations WHERE cid=? AND attempt_id=?", (cid, attempt_id))
                if cursor.rowcount != 1:
                    raise CidRegistryError("CID release does not match the durable attempt reservation.")
                db.execute("COMMIT")
            except Exception:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise

    def is_reserved(self, cid: int) -> bool:
        with self._connect() as db:
            return db.execute("SELECT 1 FROM cid_reservations WHERE cid=?", (cid,)).fetchone() is not None
