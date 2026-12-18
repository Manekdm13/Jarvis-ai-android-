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
    def __init__(self, *, observer_id: str,
                 cgroup_parent: str = "/sys/fs/cgroup/jarvis.slice",
                 netns_root: str = "/run/netns", proc_root: str = "/proc",
                 run: Callable | None = None):
        if (not isinstance(observer_id, str)
                or not re.fullmatch(r"jarvis-host-observer-[a-z0-9-]{8,32}", observer_id)):
            raise ObservationError("A provisioned, deployment-specific observer identity is required.")
        self.observer_id = observer_id
        self.cgroup_parent = Path(cgroup_parent)
        self.netns_root = Path(netns_root)
        self.proc_root = Path(proc_root)
        self.run = run

    def _process_identity_alive(self, pid: int, expected_start_ticks: int) -> bool:
        if (isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0
                or isinstance(expected_start_ticks, bool)
                or not isinstance(expected_start_ticks, int) or expected_start_ticks <= 0):
            raise ObservationError("Pinned VM PID/start-time identity is invalid.")
        stat_path = self.proc_root / str(pid) / "stat"
        try:
            raw = stat_path.read_text(encoding="ascii")
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise ObservationError("Cannot inspect the pinned VM process identity.") from exc
        close = raw.rfind(")")
        if close < 0:
            raise ObservationError("Pinned VM process stat record is malformed.")
        fields = raw[close + 1:].split()
        if len(fields) <= 19:
            raise ObservationError("Pinned VM process stat record lacks start-time ticks.")
        try:
            actual_start_ticks = int(fields[19], 10)
        except ValueError as exc:
            raise ObservationError("Pinned VM process start-time ticks are malformed.") from exc
        # A reused PID with a different kernel start time is not the VM process.
        return actual_start_ticks == expected_start_ticks

    def _visible_proc_entries(self) -> list[Path]:
        """Include per-thread proc entries; namespaces and fd tables can differ by TID."""
        try:
            processes = list(self.proc_root.iterdir())
        except OSError as exc:
            raise ObservationError("Cannot enumerate the host process table.") from exc
        entries: list[Path] = []
        for process in processes:
            if not process.name.isdecimal():
                continue
            entries.append(process)
            task_root = process / "task"
            try:
                tasks = list(task_root.iterdir())
            except FileNotFoundError as exc:
                if process.exists():
                    raise ObservationError("Cannot enumerate a live process thread table.") from exc
                continue
            except OSError as exc:
                raise ObservationError("Cannot inspect a process thread table.") from exc
            entries.extend(task for task in tasks if task.name.isdecimal())
        return entries

    def _namespace_referenced(self, expected_inode: int, namespace: str) -> bool:
        if (namespace not in {"mnt", "net"} or isinstance(expected_inode, bool)
                or not isinstance(expected_inode, int) or expected_inode <= 0):
            raise ObservationError("Pinned namespace inode or type is invalid.")
        entries = self._visible_proc_entries()
        expected = f"{namespace}:[{expected_inode}]"
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            try:
                namespace_target = os.readlink(entry / "ns" / namespace)
            except FileNotFoundError as exc:
                if entry.exists():
                    raise ObservationError("Cannot inspect a live process namespace reference.") from exc
                continue
            except OSError as exc:
                raise ObservationError("Cannot inspect a process namespace reference.") from exc
            if namespace_target == expected:
                return True
            # A bind-mounted namespace handle also pins the namespace even
            # after the originating process exits and closes every FD.
            try:
                mount_lines = (entry / "mountinfo").read_text(encoding="utf-8").splitlines()
            except FileNotFoundError as exc:
                if entry.exists():
                    raise ObservationError("Cannot inspect a live namespace mount table.") from exc
                continue
            except OSError as exc:
                raise ObservationError("Cannot inspect namespace bind mounts.") from exc
            for mount_line in mount_lines:
                fields = mount_line.split()
                if len(fields) < 10 or "-" not in fields:
                    raise ObservationError("Malformed mountinfo while inspecting namespace handles.")
                separator = fields.index("-")
                if separator + 1 >= len(fields) or fields[separator + 1] != "nsfs":
                    continue
                mountpoint = self._unescape_mount_field(fields[4])
                candidate = entry / "root" / mountpoint.lstrip("/")
                try:
                    mount_info = candidate.stat()
                except FileNotFoundError as exc:
                    if entry.exists():
                        raise ObservationError("Cannot inspect a live nsfs bind mount.") from exc
                    break
                except OSError as exc:
                    raise ObservationError("Cannot inspect an nsfs bind mount.") from exc
                if mount_info.st_ino == expected_inode:
                    return True
            fd_dir = entry / "fd"
            try:
                descriptors = list(fd_dir.iterdir())
            except FileNotFoundError as exc:
                if entry.exists():
                    raise ObservationError("Cannot inspect live process namespace file descriptors.") from exc
                continue
            except OSError as exc:
                raise ObservationError("Cannot inspect process namespace file descriptors.") from exc
            for descriptor in descriptors:
                try:
                    target = os.readlink(descriptor)
                except FileNotFoundError:
                    if not entry.exists():
                        break
                    continue
                except OSError as exc:
                    raise ObservationError("Cannot inspect a process file descriptor.") from exc
                if target == expected:
                    return True
        return False

    def _tap_present_anywhere(self, tap_name: str) -> bool:
        """Inspect process namespaces and named idle namespaces for a leaked TAP."""
        entries = self._visible_proc_entries()
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            try:
                lines = (entry / "net" / "dev").read_text(encoding="ascii").splitlines()
            except FileNotFoundError as exc:
                if entry.exists():
                    raise ObservationError("Cannot inspect a live process network interface table.") from exc
                continue
            except OSError as exc:
                raise ObservationError("Cannot inspect a process network interface table.") from exc
            for line in lines[2:]:
                if ":" not in line:
                    continue
                interface = line.split(":", 1)[0].strip().split("@", 1)[0]
                if interface == tap_name:
                    return True
        # A namespace can be held only by its /run/netns bind mount, with no
        # process currently inside it. Inspect every named namespace too.
        if self.run is not None:
            try:
                named_namespaces = list(self.netns_root.iterdir())
            except OSError as exc:
                raise ObservationError("Cannot enumerate named network namespaces.") from exc
            for namespace in named_namespaces:
                if not namespace.exists():
                    continue
                if not _ID.fullmatch(namespace.name) or namespace.is_symlink():
                    raise ObservationError("Named network namespace handle is unsafe.")
                try:
                    result = self.run(
                        ["/usr/sbin/ip", "-n", namespace.name, "link", "show", "dev", tap_name],
                        stdin=-3, stdout=-1, stderr=-1, text=True, timeout=5,
                        check=False, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"},
                    )
                except Exception as exc:
                    raise ObservationError("Cannot inspect TAP state in a named network namespace.") from exc
                if getattr(result, "returncode", 1) == 0:
                    return True
                stderr = str(getattr(result, "stderr", ""))
                if "does not exist" not in stderr.lower():
                    raise ObservationError("Named namespace TAP inspection was inconclusive.")
        return False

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
        return re.sub(r"\\([0-7]{3})", lambda match: chr(int(match.group(1), 8)), value)

    def _mounts_beneath(self, jail_root: str) -> list[tuple[int, str]]:
        """Find mounts pinned beneath the attempt jail in every visible mount namespace.

        Checking only whether the jail directory was deleted is insufficient:
        an open mount can keep a filesystem alive after its path is removed.
        The observer therefore scans each process and thread's mountinfo,
        including its own namespace, and fails closed if any mount table cannot be read.
        """
        root = os.path.normpath(jail_root)
        found: list[tuple[int, str]] = []
        entries = self._visible_proc_entries()
        for entry in entries:
            if not entry.name.isdecimal():
                continue
            mountinfo = entry / "mountinfo"
            try:
                lines = mountinfo.read_text(encoding="utf-8").splitlines()
            except FileNotFoundError as exc:
                # A vanished /proc/<pid> entry means the process exited after
                # enumeration. If the directory still exists, missing mountinfo
                # is an unreadable live namespace and absence cannot be proven.
                if entry.exists():
                    raise ObservationError("Cannot inspect a live process mount namespace.") from exc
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

    def observe(self, *, attempt_id: str, netns_name: str, netns_inode: int,
                mount_namespace_inode: int, tap_name: str, cgroup_path: str,
                jail_root: str, vm_pid: int, vm_start_time_ticks: int) -> TeardownEvidence:
        if not _ID.fullmatch(attempt_id):
            raise ObservationError("Invalid attempt identity.")
        expected_cgroup = self.cgroup_parent / attempt_id
        if Path(cgroup_path) != expected_cgroup:
            raise ObservationError("Cgroup path does not match the observer's configured root.")
        if not _ID.fullmatch(netns_name) or not tap_name or len(tap_name) > 15:
            raise ObservationError("Invalid network resource identity.")
        vm_identity_alive = self._process_identity_alive(vm_pid, vm_start_time_ticks)
        processes = self._matching_processes(attempt_id)
        cgroup_exists = expected_cgroup.exists()
        cgroup_procs = ""
        if cgroup_exists:
            try:
                cgroup_procs = (expected_cgroup / "cgroup.procs").read_text(encoding="ascii").strip()
            except OSError as exc:
                raise ObservationError("Cannot read attempt cgroup process membership.") from exc
        namespace_referenced = self._namespace_referenced(netns_inode, "net")
        mount_namespace_referenced = self._namespace_referenced(mount_namespace_inode, "mnt")
        netns_exists = (self.netns_root / netns_name).exists() or namespace_referenced
        jail_exists = Path(jail_root).exists()
        mounted_paths = self._mounts_beneath(jail_root)
        # A TAP interface is global to its network namespace. Its absence must
        # be checked through an independently privileged iproute2 probe.
        tap_absent = False
        if self.run is not None:
            result = self.run(["/usr/sbin/ip", "link", "show", "dev", tap_name],
                              stdin=-3, stdout=-1, stderr=-1, text=True, timeout=5,
                              check=False, env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C"})
            tap_absent = getattr(result, "returncode", 1) != 0
        tap_absent = tap_absent and not self._tap_present_anywhere(tap_name)
        if vm_identity_alive or processes or cgroup_procs or cgroup_exists or netns_exists or mount_namespace_referenced or jail_exists or mounted_paths or not tap_absent:
            return TeardownEvidence(False, False, False, False, False, False,
                                    self.observer_id, attempt_id)
        return TeardownEvidence(True, True, True, True, True, True,
                                self.observer_id, attempt_id)
