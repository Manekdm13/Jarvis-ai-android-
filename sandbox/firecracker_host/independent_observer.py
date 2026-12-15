"""Read-only teardown observer for a separately credentialed host service.

This observer is intentionally separate from the launcher/resource manager.
It reads kernel process and cgroup state and checks namespace/TAP/mount handles.
It does not claim cryptographic independence: deployment must run it as a
separate systemd service identity with a pinned signing key and protected IPC.
"""
from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Callable

from .supervisor import TeardownEvidence


class ObservationError(RuntimeError):
    """The observer cannot establish an unambiguous teardown result."""


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


class IndependentTeardownObserver:
    def __init__(self, *, cgroup_parent: str = "/sys/fs/cgroup/jarvis.slice",
                 netns_root: str = "/run/netns", proc_root: str = "/proc",
                 run: Callable | None = None):
        self.cgroup_parent = Path(cgroup_parent)
        self.netns_root = Path(netns_root)
        self.proc_root = Path(proc_root)
        self.run = run

    def _matching_processes(self, attempt_id: str) -> list[int]:
        matches = []
        try:
            entries = list(self.proc_root.iterdir())
        except OSError as exc:
            raise ObservationError("Cannot enumerate host process table.") from exc
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            try:
                cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", "replace")
                cgroup = (entry / "cgroup").read_text(encoding="ascii")
            except (OSError, PermissionError):
                # An unreadable process makes absence impossible to prove.
                raise ObservationError("Process table contains an unreadable entry.")
            if "jailer" in cmdline and attempt_id in cmdline or attempt_id in cgroup:
                matches.append(int(entry.name))
        return matches

    def observe(self, *, attempt_id: str, netns_name: str, tap_name: str,
                cgroup_path: str, jail_root: str) -> TeardownEvidence:
        if not _ID.fullmatch(attempt_id):
            raise ObservationError("Invalid attempt identity.")
        expected_cgroup = self.cgroup_parent / attempt_id
        if Path(cgroup_path) != expected_cgroup:
            raise ObservationError("Cgroup path does not match the observer's configured root.")
        if not _ID.fullmatch(netns_name) or not tap_name or len(tap_name) > 15:
            raise ObservationError("Invalid network resource identity.")
        processes = self._matching_processes(attempt_id)
        cgroup_exists = expected_cgroup.exists()
        cgroup_procs = ""
        if cgroup_exists:
            try:
                cgroup_procs = (expected_cgroup / "cgroup.procs").read_text(encoding="ascii").strip()
            except OSError as exc:
                raise ObservationError("Cannot read attempt cgroup process membership.") from exc
        netns_exists = (self.netns_root / netns_name).exists()
        jail_exists = Path(jail_root).exists()
        # A TAP interface is global to its network namespace. Its absence must
        # be checked through an independently privileged iproute2 probe.
        tap_absent = False
        if self.run is not None:
            result = self.run(["/usr/sbin/ip", "link", "show", "dev", tap_name],
                              stdin=-3, stdout=-1, stderr=-1, text=True, timeout=5,
                              check=False, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"})
            tap_absent = getattr(result, "returncode", 1) != 0
        if processes or cgroup_procs or cgroup_exists or netns_exists or jail_exists or not tap_absent:
            return TeardownEvidence(False, False, False, False, False, False,
                                    "host-observer-unqualified", attempt_id)
        return TeardownEvidence(True, True, True, True, True, True,
                                "host-observer-unqualified", attempt_id)
