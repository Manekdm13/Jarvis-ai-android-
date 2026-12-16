"""Constrained command-profile runtime for the Firecracker guest.

This module is guest-side only. It refuses to run unless systemd has applied
no-new-privileges, seccomp, zero capabilities, a non-root identity, and the
expected read-only workspace / writable output mounts.
"""
from __future__ import annotations

import os
import selectors
import signal
import subprocess
import time
from pathlib import Path
from typing import Any

from .guest_init import GuestInitError

MAX_OUTPUT_BYTES = 64 * 1024
PROFILES: dict[str, tuple[str, ...]] = {
    "python-tests": (
        "/usr/bin/python3", "-I", "-X", "pycache_prefix=/tmp/pycache", "-c",
        "import sys,unittest; sys.path.insert(0,'/workspace'); "
        "result=unittest.TextTestRunner(verbosity=2).run("
        "unittest.defaultTestLoader.discover('/workspace/tests')); "
        "raise SystemExit(not result.wasSuccessful())",
    ),
    "python-compile": (
        "/usr/bin/python3", "-I", "-X", "pycache_prefix=/tmp/pycache", "-c",
        "import compileall; raise SystemExit("
        "not compileall.compile_dir('/workspace', quiet=1, force=True))",
    ),
}


def _mount_fields(line: str) -> tuple[int, int, str, set[str]]:
    """Parse mount identity and flags without assuming mountpoints are unique.

    Linux permits mounts to be stacked at one pathname. The mount ID and
    parent ID encode that relationship; duplicate mount IDs or an invalid
    same-path parent chain remain a hard failure.
    """
    try:
        left, right = line.split(" - ", 1)
        fields = left.split()
        if len(fields) < 6 or not right.strip():
            raise ValueError("missing mount fields")
        mount_id, parent_id = int(fields[0], 10), int(fields[1], 10)
        if mount_id <= 0 or parent_id <= 0:
            raise ValueError("invalid mount identity")
        mountpoint = fields[4]
        options = set(fields[5].split(","))
        # Mountinfo escapes space, tab, newline and backslash as octal sequences.
        for escaped, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
            mountpoint = mountpoint.replace(escaped, char)
        return mount_id, parent_id, mountpoint, options
    except (ValueError, IndexError) as exc:
        raise GuestInitError("Guest mountinfo is malformed.") from exc


def _topmost_mount_options(
    records: list[tuple[int, int, set[str]]],
) -> set[str]:
    """Return options for the visible top mount in a valid same-path stack."""
    by_id = {mount_id: parent_id for mount_id, parent_id, _ in records}
    if len(by_id) != len(records):
        raise GuestInitError("Guest mountinfo contains duplicate mount IDs.")
    ids = set(by_id)
    children: dict[int, list[int]] = {mount_id: [] for mount_id in ids}
    roots = []
    for mount_id, parent_id, _ in records:
        if parent_id in ids:
            children[parent_id].append(mount_id)
        else:
            roots.append(mount_id)
    if len(roots) != 1 or any(len(items) > 1 for items in children.values()):
        raise GuestInitError("Guest mountinfo contains an invalid stacked-mount chain.")
    visited: set[int] = set()
    current = roots[0]
    while current not in visited:
        visited.add(current)
        next_ids = children[current]
        if not next_ids:
            break
        current = next_ids[0]
    if len(visited) != len(ids):
        raise GuestInitError("Guest mountinfo contains a cyclic or disconnected mount stack.")
    options_by_id = {mount_id: options for mount_id, _, options in records}
    return options_by_id[current]


def _identity_values(fields: dict[str, str], key: str) -> tuple[int, int, int, int]:
    """Read Linux's four real/effective/saved/filesystem IDs from proc status."""
    raw = fields.get(key, "").split()
    if len(raw) != 4:
        raise GuestInitError(f"Guest {key.lower()} identity is missing or malformed.")
    try:
        values = tuple(int(value, 10) for value in raw)
    except ValueError as exc:
        raise GuestInitError(f"Guest {key.lower()} identity is malformed.") from exc
    return values  # type: ignore[return-value]


def verify_guest_confinement(
    *,
    status_text: str | None = None,
    mountinfo_text: str | None = None,
    uid_values: tuple[int, int, int, int] | None = None,
    gid_values: tuple[int, int, int, int] | None = None,
) -> None:
    """Fail closed unless the guest service is under its required OS sandbox."""
    try:
        status = status_text if status_text is not None else Path("/proc/self/status").read_text()
        mountinfo = mountinfo_text if mountinfo_text is not None else Path("/proc/self/mountinfo").read_text()
        fields = {}
        for line in status.splitlines():
            if ":" in line:
                key, value = line.split(":", 1)
                fields[key] = value.strip()
        no_new_privs = fields.get("NoNewPrivs")
        seccomp = fields.get("Seccomp")
        cap_eff = fields.get("CapEff")
        if no_new_privs != "1" or seccomp != "2" or cap_eff is None or int(cap_eff, 16) != 0:
            raise GuestInitError("Guest service lacks no-new-privileges, seccomp, or zero capabilities.")
        # Python's os.getresuid()/getresgid() expose only three IDs on Linux.
        # /proc/self/status supplies all four, including filesystem UID/GID.
        uids = uid_values if uid_values is not None else _identity_values(fields, "Uid")
        gids = gid_values if gid_values is not None else _identity_values(fields, "Gid")
        if len(uids) != 4 or any(isinstance(uid, bool) or not isinstance(uid, int) or uid <= 0 for uid in uids):
            raise GuestInitError("Guest service must run with a non-root real/effective/saved/fs UID.")
        if len(gids) != 4 or any(isinstance(gid, bool) or not isinstance(gid, int) or gid <= 0 for gid in gids):
            raise GuestInitError("Guest service must run with a non-root real/effective/saved/fs GID.")
        mounts: dict[str, list[tuple[int, int, set[str]]]] = {}
        seen_mount_ids: set[int] = set()
        for line in mountinfo.splitlines():
            mount_id, parent_id, mountpoint, options = _mount_fields(line)
            if mount_id in seen_mount_ids:
                raise GuestInitError("Guest mountinfo contains duplicate mount IDs.")
            seen_mount_ids.add(mount_id)
            mounts.setdefault(mountpoint, []).append((mount_id, parent_id, options))
        workspace_options = (
            _topmost_mount_options(mounts["/workspace"])
            if "/workspace" in mounts else set()
        )
        output_options = (
            _topmost_mount_options(mounts["/output"])
            if "/output" in mounts else set()
        )
        if not {"ro", "nosuid", "nodev", "noexec"}.issubset(workspace_options):
            raise GuestInitError("Approved workspace lacks required read-only/noexec/nosuid/nodev mount flags.")
        if not {"rw", "nosuid", "nodev", "noexec"}.issubset(output_options):
            raise GuestInitError("Quarantined output mount lacks required writable/noexec/nosuid/nodev flags.")
    except (OSError, ValueError, TypeError) as exc:
        raise GuestInitError("Guest confinement state could not be verified.") from exc


class FixedProfileExecutor:
    """Run only fixed argv vectors; requests cannot supply commands or paths."""

    def __init__(self, *, popen: Any = subprocess.Popen,
                 monotonic: Any = time.monotonic,
                 selector_factory: Any = selectors.DefaultSelector):
        self._popen = popen
        self._monotonic = monotonic
        self._selector_factory = selector_factory

    def __call__(self, profile: str, timeout_seconds: int) -> tuple[int, bytes]:
        verify_guest_confinement()
        argv = PROFILES.get(profile)
        if argv is None:
            raise GuestInitError("Guest command profile is not allowlisted.")
        if isinstance(timeout_seconds, bool) or not isinstance(timeout_seconds, int) or not 1 <= timeout_seconds <= 3600:
            raise GuestInitError("Guest command timeout is outside hard bounds.")
        env = {
            "PATH": "/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "HOME": "/nonexistent",
            "TMPDIR": "/tmp",
            "PYTHONPYCACHEPREFIX": "/tmp/pycache",
        }
        try:
            process = self._popen(
                list(argv), cwd="/workspace", env=env,
                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, close_fds=True, start_new_session=True,
            )
        except OSError as exc:
            raise GuestInitError("Allowlisted guest command could not be started.") from exc
        if process.stdout is None:
            raise GuestInitError("Guest command output pipe is unavailable.")
        output = bytearray()
        selector = self._selector_factory()
        selector.register(process.stdout, selectors.EVENT_READ)
        deadline = self._monotonic() + timeout_seconds
        try:
            while True:
                remaining = deadline - self._monotonic()
                if remaining <= 0:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait()
                    raise GuestInitError("Guest command exceeded its wall-clock limit.")
                events = selector.select(min(remaining, 0.25))
                for key, _ in events:
                    chunk = os.read(key.fileobj.fileno(), min(8192, MAX_OUTPUT_BYTES + 1 - len(output)))
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    output.extend(chunk)
                    if len(output) > MAX_OUTPUT_BYTES:
                        os.killpg(process.pid, signal.SIGKILL)
                        process.wait()
                        raise GuestInitError("Guest command exceeded its output budget.")
                if process.poll() is not None and not selector.get_map():
                    break
            return int(process.returncode), bytes(output)
        finally:
            selector.close()
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
