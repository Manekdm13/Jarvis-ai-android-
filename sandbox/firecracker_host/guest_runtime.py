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
    # Node 24 is pinned in the immutable guest image. This runs the
    # dependency-free specialist integration test, not the full Worker suite.
    "worker-specialists": (
        "/usr/bin/node", "--jitless", "--no-expose-wasm", "--experimental-strip-types", "--test",
        "worker/test/specialist_execution.integration.test.mjs",
    ),
}


def _mount_fields(line: str) -> tuple[str, set[str]]:
    try:
        left, right = line.split(" - ", 1)
        fields = left.split()
        mountpoint = fields[4]
        options = set(fields[5].split(","))
        # Mountinfo escapes space, tab, newline and backslash as octal sequences.
        for escaped, char in (("\\040", " "), ("\\011", "\t"), ("\\012", "\n"), ("\\134", "\\")):
            mountpoint = mountpoint.replace(escaped, char)
        if not right:
            raise ValueError("missing filesystem details")
        return mountpoint, options
    except (ValueError, IndexError) as exc:
        raise GuestInitError("Guest mountinfo is malformed.") from exc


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
        # systemd's PrivateTmp/PrivateDevices and other namespace setup can
        # legitimately stack unrelated mountpoints. Only the two mounts that
        # define the guest trust boundary must be unique; ambiguity there fails closed.
        mounts = {}
        required_mountpoints = {"/workspace", "/output", "/run/jarvis/credentials"}
        for line in mountinfo.splitlines():
            mountpoint, options = _mount_fields(line)
            if mountpoint not in required_mountpoints:
                continue
            if mountpoint in mounts:
                raise GuestInitError(
                    f"Guest mountinfo contains an ambiguous {mountpoint} mount."
                )
            mounts[mountpoint] = options
        workspace_options = mounts.get("/workspace", set())
        output_options = mounts.get("/output", set())
        credential_options = mounts.get("/run/jarvis/credentials", set())
        if not {"ro", "nosuid", "nodev", "noexec"}.issubset(workspace_options):
            raise GuestInitError("Approved workspace lacks required read-only/noexec/nosuid/nodev mount flags.")
        if not {"rw", "nosuid", "nodev", "noexec"}.issubset(output_options):
            raise GuestInitError("Quarantined output mount lacks required writable/noexec/nosuid/nodev flags.")
        if not {"ro", "nosuid", "nodev", "noexec"}.issubset(credential_options):
            raise GuestInitError("Guest TLS credentials lack required read-only/noexec/nosuid/nodev mount flags.")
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
            # subprocess uses negative return codes for signal termination;\n            # normalize to the conventional 128 + signal range so the guest\n            # protocol can report the failure instead of crashing the agent.\n            returncode = int(process.returncode)\n            if returncode < 0:\n                returncode = min(255, 128 + (-returncode))\n            return returncode, bytes(output)
        finally:
            selector.close()
            if process.poll() is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
