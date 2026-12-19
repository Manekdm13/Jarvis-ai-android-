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
                 jailer_root: str = "/srv/jailer/firecracker",
                 run: Callable | None = None):
        self.cgroup_parent = Path(cgroup_parent)
        self.netns_root = Path(netns_root)
        self.proc_root = Path(proc_root)
        self.jailer_root = Path(jailer_root)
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

    @staticmethod
    def _unescape_mount_field(value: str) -> str:
        # procfs mountinfo escapes space, tab, newline and backslash as octal.
        return re.sub(r"\\\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)

    def _namespace_holders(self, expected_inode: int) -> list[int]:
        """Find every process still holding the exact attempt network namespace."""
        if isinstance(expected_inode, bool) or not isinstance(expected_inode, int) or expected_inode <= 0:
            raise ObservationError("Expected network namespace inode is invalid.")
        holders = []
        try:
            entries = list(self.proc_root.iterdir())
        except OSError as exc:
            raise ObservationError("Cannot enumerate network namespace holders.") from exc
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            namespace_link = entry / "ns" / "net"
            try:
                target = os.readlink(namespace_link)
            except FileNotFoundError:
                # Process exited between enumeration and inspection.
                continue
            except PermissionError as exc:
                raise ObservationError("Cannot inspect a process network namespace identity.") from exc
            except OSError as exc:
                raise ObservationError("Cannot inspect a process network namespace identity.") from exc
            match = re.fullmatch(r"net:\[(\d+)\]", target)
            if match and int(match.group(1)) == expected_inode:
                holders.append(int(entry.name))
        return holders

    def _mounts_beneath(self, jail_root: str) -> list[tuple[int, str]]:
        """Find mounts pinned beneath the attempt jail in every visible mount namespace.

        Checking only whether the jail directory was deleted is insufficient:
        an open mount can keep a filesystem alive after its path is removed.
        The observer therefore scans each process's mountinfo, including its
        own namespace, and fails closed if any mount table cannot be read.
        """
        root = os.path.normpath(jail_root)
        found: list[tuple[int, str]] = []
        try:
            entries = list(self.proc_root.iterdir())
        except OSError as exc:
            raise ObservationError("Cannot enumerate mount namespaces.") from exc
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            mountinfo = entry / "mountinfo"
            try:
                lines = mountinfo.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                # Process exited between enumeration and inspection.
                continue
            except PermissionError as exc:
                raise ObservationError("Cannot inspect a process mount namespace.") from exc
            except OSError as exc:
                raise ObservationError("Cannot inspect a process mount namespace.") from exc
            for line in lines:
                fields = line.split()
                if len(fields) < 6:
                    raise ObservationError("Malformed procfs mountinfo entry.")
                mountpoint = os.path.normpath(self._unescape_mount_field(fields[4]))
                if mountpoint == root or mountpoint.startswith(root + os.sep):
                    found.append((int(entry.name), mountpoint))
        return found

    def observe(self, *, attempt_id: str, netns_name: str, tap_name: str,
                cgroup_path: str, jail_root: str, expected_netns_inode: int) -> TeardownEvidence:
        if not _ID.fullmatch(attempt_id):
            raise ObservationError("Invalid attempt identity.")
        expected_cgroup = self.cgroup_parent / attempt_id
        if Path(cgroup_path) != expected_cgroup:
            raise ObservationError("Cgroup path does not match the observer's configured root.")
        expected_jail_root = self.jailer_root / attempt_id / "root"
        if Path(jail_root) != expected_jail_root:
            raise ObservationError("Jail root does not match the observer's configured root.")
        if (self.jailer_root.is_symlink()
                or (self.jailer_root / attempt_id).is_symlink()
                or expected_jail_root.is_symlink()):
            raise ObservationError("Jail root path contains a symbolic link.")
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
        netns_handle = self.netns_root / netns_name
        if netns_handle.is_symlink():
            raise ObservationError("Network namespace handle was replaced by a symlink.")
        netns_exists = netns_handle.exists()
        namespace_holders = self._namespace_holders(expected_netns_inode)
        netns_removed = not netns_exists and not namespace_holders
        jail_exists = Path(jail_root).exists()
        mounted_paths = self._mounts_beneath(jail_root)
        # A TAP interface is global to its network namespace. Its absence must
        # be checked through an independently privileged iproute2 probe.
        if self.run is None:
            raise ObservationError("Cannot independently inspect TAP device state.")
        # The TAP is created inside this per-attempt namespace. While the
        # namespace exists teardown is already unqualified, so do not enter it
        # with CAP_SYS_ADMIN merely to inspect a device that must be destroyed
        # together with the namespace. Once the namespace is gone, verify that
        # no same-name TAP leaked into the observer's default namespace.
        tap_absent = False
        if netns_removed:
            try:
                result = self.run(["/usr/sbin/ip", "link", "show", "dev", tap_name],
                                  stdin=-3, stdout=-1, stderr=-1, text=True,
                                  timeout=5, check=False,
                                  env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"})
            except Exception as exc:
                raise ObservationError("Cannot independently inspect TAP device state.") from exc
            return_code = getattr(result, "returncode", None)
            diagnostic = (str(getattr(result, "stdout", "")) + "\n" +
                          str(getattr(result, "stderr", ""))).lower()
            if return_code == 0:
                tap_absent = False
            elif return_code == 1 and ("does not exist" in diagnostic or "cannot find device" in diagnostic):
                tap_absent = True
            else:
                raise ObservationError("TAP absence could not be proven from the host network namespace.")
        if processes or namespace_holders or cgroup_procs or cgroup_exists or not netns_removed or jail_exists or mounted_paths or not tap_absent:
            return TeardownEvidence(False, False, False, False, False, False,
                                    "host-observer-unqualified", attempt_id)
        return TeardownEvidence(True, True, True, True, True, True,
                                "host-observer-unqualified", attempt_id)
