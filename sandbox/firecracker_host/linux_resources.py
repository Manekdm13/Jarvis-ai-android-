"""Fail-closed Linux cgroup-v2 and network-namespace resource primitives.

This module creates host-side resource boundaries only. It deliberately does
not launch Firecracker, attach a guest, sign receipts, or claim independent
teardown. The configured cgroup parent must be pre-created and delegated by
host administration; this code never changes global cgroup controller policy.
"""
from __future__ import annotations

import os
import re
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")
_REQUIRED = {"cpu", "memory", "pids", "io"}
_MAX_CPU_MILLIS = 16_000
_MAX_MEMORY_BYTES = 16 * 1024**3
_MAX_PIDS = 512
_MAX_IO_BPS = 10 * 1024**3


class LinuxIsolationError(RuntimeError):
    """A host resource boundary could not be established or verified."""


@dataclass(frozen=True)
class Boundary:
    attempt_id: str
    cgroup_path: str
    netns_name: str
    netns_inode: int
    tap_name: str
    nft_table: str
    cpu_millis: int
    memory_bytes: int
    pids: int
    io_device: str
    io_read_bps: int
    io_write_bps: int


class LinuxResourceManager:
    """Create bounded cgroup-v2 and isolated no-route network resources.

    runner is injectable for unit tests. Production must use subprocess.run
    without a shell and a fixed, root-owned executable PATH. cgroup_parent
    must be an administrator-created delegated subtree with controllers already
    enabled. No command or path is accepted from a mission payload.
    """

    def __init__(
        self,
        *,
        cgroup_parent: str = "/sys/fs/cgroup/jarvis.slice",
        netns_root: str = "/run/netns",
        runner: Callable[..., Any] | None = None,
        euid: Callable[[], int] = os.geteuid,
        exists: Callable[[str], bool] = os.path.exists,
        read_text: Callable[[str], str] | None = None,
        write_text: Callable[[str, str], None] | None = None,
        stat_path: Callable[[str], Any] | None = None,
        expected_owner_uid: int = 0,
        io_device: tuple[int, int] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        kill_timeout_seconds: float = 5.0,
    ):
        self.cgroup_parent = Path(cgroup_parent)
        self.netns_root = Path(netns_root)
        self.runner = runner or self._run
        self.euid = euid
        self.expected_owner_uid = expected_owner_uid
        self.io_device = io_device
        self.exists = exists
        self.read_text = read_text or (lambda p: Path(p).read_text(encoding="ascii").strip())
        self.write_text = write_text or self._write_control
        self.stat_path = stat_path or (lambda value: Path(value).stat(follow_symlinks=False))
        self.monotonic = monotonic
        self.sleep = sleep
        if (isinstance(kill_timeout_seconds, bool) or not isinstance(kill_timeout_seconds, (int, float))
                or not 0 < kill_timeout_seconds <= 30):
            raise LinuxIsolationError("Cgroup kill timeout is outside hard bounds.")
        self.kill_timeout_seconds = float(kill_timeout_seconds)
        self._active: dict[str, Boundary] = {}

    @staticmethod
    def _run(argv: list[str], *, input_text: str | None = None, timeout: int = 10):
        return subprocess.run(
            argv, input=input_text, stdin=subprocess.DEVNULL if input_text is None else None,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            timeout=timeout, check=False,
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"},
        )

    @staticmethod
    def _write_control(path: str, value: str) -> None:
        fd = os.open(path, os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0))
        try:
            os.write(fd, value.encode("ascii"))
        finally:
            os.close(fd)

    def _command(self, argv: list[str], *, input_text: str | None = None) -> str:
        try:
            result = self.runner(argv, input_text=input_text, timeout=10)
        except Exception as exc:
            raise LinuxIsolationError("Host command failed: " + argv[0]) from exc
        if getattr(result, "returncode", 1) != 0:
            stderr = str(getattr(result, "stderr", ""))[:300]
            raise LinuxIsolationError("Host command rejected: " + argv[0] + ": " + stderr)
        return str(getattr(result, "stdout", ""))

    def _validate(self, attempt_id: str, limits: dict[str, int]) -> tuple[int, int, int, int, int]:
        if not isinstance(attempt_id, str) or not _ID.fullmatch(attempt_id):
            raise LinuxIsolationError("Attempt ID is not a safe host resource identifier.")
        if not isinstance(limits, dict) or set(limits) != {"cpu_millis", "memory_bytes", "pids", "io_read_bps", "io_write_bps"}:
            raise LinuxIsolationError("Exact CPU, memory, PID, and block-I/O limits are required.")
        values = []
        for name, cap in (
            ("cpu_millis", _MAX_CPU_MILLIS),
            ("memory_bytes", _MAX_MEMORY_BYTES),
            ("pids", _MAX_PIDS),
            ("io_read_bps", _MAX_IO_BPS),
            ("io_write_bps", _MAX_IO_BPS),
        ):
            value = limits[name]
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0 or value > cap:
                raise LinuxIsolationError("Invalid or over-cap resource limit: " + name)
            values.append(value)
        if (not isinstance(self.io_device, tuple) or len(self.io_device) != 2
                or any(isinstance(part, bool) or not isinstance(part, int) or part < 0 for part in self.io_device)):
            raise LinuxIsolationError("A trusted block-device major/minor pair is required for I/O enforcement.")
        return tuple(values)

    def _preflight(self) -> None:
        if self.euid() != 0:
            raise LinuxIsolationError("Linux resource manager must run in its dedicated root service.")
        try:
            parent_stat = self.cgroup_parent.stat(follow_symlinks=False)
        except OSError as exc:
            raise LinuxIsolationError("Administrator-delegated cgroup parent is missing.") from exc
        if not stat.S_ISDIR(parent_stat.st_mode) or stat.S_ISLNK(parent_stat.st_mode):
            raise LinuxIsolationError("Cgroup parent must be a real directory.")
        if (parent_stat.st_uid != self.expected_owner_uid
                or stat.S_IMODE(parent_stat.st_mode) != 0o755):
            raise LinuxIsolationError(
                "Cgroup parent must be root-owned mode 0755 so the separate observer can read cgroup.procs."
            )
        controllers_path = str(self.cgroup_parent / "cgroup.controllers")
        try:
            available = set(self.read_text(controllers_path).split())
            enabled = set(self.read_text(str(self.cgroup_parent / "cgroup.subtree_control")).replace("+", "").split())
        except OSError as exc:
            raise LinuxIsolationError("Cgroup v2 controller state cannot be read.") from exc
        missing = _REQUIRED - available
        if missing or not _REQUIRED <= enabled:
            raise LinuxIsolationError("Required cgroup v2 controllers are missing or not delegated.")
        if not self.exists(str(self.netns_root)):
            raise LinuxIsolationError("Network namespace mountpoint is unavailable.")

    def create(self, attempt_id: str, limits: dict[str, int]) -> Boundary:
        cpu, memory, pids, io_read, io_write = self._validate(attempt_id, limits)
        self._preflight()
        if attempt_id in self._active:
            raise LinuxIsolationError("Attempt already has a resource boundary.")
        cgroup = self.cgroup_parent / attempt_id
        netns = "jv-" + attempt_id
        tap = "jvt" + attempt_id[:9]
        table = "jv_" + attempt_id.replace("-", "_")
        if len(tap) > 15:
            raise LinuxIsolationError("Generated TAP name exceeds Linux interface limit.")
        if cgroup.exists() or self.exists(str(self.netns_root / netns)):
            raise LinuxIsolationError("Attempt resource name already exists; refusing reuse.")

        created_cgroup = False
        created_netns = False
        created_table = False
        try:
            cgroup.mkdir(mode=0o755)
            created_cgroup = True
            if not self.exists(str(cgroup / "cgroup.kill")):
                raise LinuxIsolationError(
                    "Kernel cgroup.kill support is required to terminate every process in the attempt tree."
                )
            self.write_text(str(cgroup / "cpu.max"), f"{cpu * 100} 100000")
            self.write_text(str(cgroup / "memory.max"), str(memory))
            # Prevent cgroup memory pressure from silently spilling guest
            # allocations into host swap outside the approved memory budget.
            self.write_text(str(cgroup / "memory.swap.max"), "0")
            self.write_text(str(cgroup / "pids.max"), str(pids))
            io_device = f"{self.io_device[0]}:{self.io_device[1]}"
            io_max = f"{io_device} rbps={io_read} wbps={io_write}"
            self.write_text(str(cgroup / "io.max"), io_max)
            if (
                self.read_text(str(cgroup / "cpu.max")) != f"{cpu * 100} 100000"
                or self.read_text(str(cgroup / "memory.max")) != str(memory)
                or self.read_text(str(cgroup / "memory.swap.max")) != "0"
                or self.read_text(str(cgroup / "pids.max")) != str(pids)
                or self.read_text(str(cgroup / "io.max")) != io_max
            ):
                raise LinuxIsolationError("Kernel cgroup limit readback did not match requested values.")

            self._command(["/usr/sbin/ip", "netns", "add", netns])
            created_netns = True
            try:
                netns_handle = self.netns_root / netns
                if netns_handle.is_symlink():
                    raise LinuxIsolationError("Network namespace handle must not be a symlink.")
                netns_info = self.stat_path(str(netns_handle))
                netns_inode = netns_info.st_ino
            except (OSError, AttributeError) as exc:
                raise LinuxIsolationError("Cannot capture the new network namespace inode.") from exc
            if isinstance(netns_inode, bool) or not isinstance(netns_inode, int) or netns_inode <= 0:
                raise LinuxIsolationError("New network namespace inode is invalid.")
            self._command(["/usr/sbin/ip", "-n", netns, "link", "set", "lo", "down"])
            self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/ip",
                           "tuntap", "add", "dev", tap, "mode", "tap"])
            self._command(["/usr/sbin/ip", "-n", netns, "link", "set", tap, "up"])
            self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "add", "table", "inet", table])
            created_table = True
            self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "add", "chain", "inet", table, "input",
                           "{ type filter hook input priority 0; policy drop; }"])
            self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "add", "chain", "inet", table, "output",
                           "{ type filter hook output priority 0; policy drop; }"])
            self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "add", "chain", "inet", table, "forward",
                           "{ type filter hook forward priority 0; policy drop; }"])
            ruleset = self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "list", "table", "inet", table])
            self._verify_default_drop_ruleset(ruleset)
            boundary = Boundary(attempt_id, str(cgroup), netns, netns_inode, tap, table, cpu, memory, pids, io_device, io_read, io_write)
            self._active[attempt_id] = boundary
            return boundary
        except Exception:
            # Best-effort rollback is not teardown proof. Caller must quarantine.
            # Remove namespace-local firewall state while the namespace still
            # exists. Deleting the namespace first makes the nft command
            # impossible and leaves rollback ordering dependent on implicit
            # kernel cleanup rather than an explicit, checked operation.
            if created_table and created_netns:
                try:
                    self._command(["/usr/sbin/ip", "netns", "exec", netns, "/usr/sbin/nft", "delete", "table", "inet", table])
                except Exception:
                    pass
            if created_netns:
                try:
                    self._command(["/usr/sbin/ip", "netns", "del", netns])
                except Exception:
                    pass
            if created_cgroup:
                try:
                    if (cgroup / "cgroup.procs").exists() and self.read_text(str(cgroup / "cgroup.procs")):
                        raise LinuxIsolationError("Cannot remove non-empty cgroup during rollback.")
                    cgroup.rmdir()
                except Exception:
                    pass
            raise

    @staticmethod
    def _verify_default_drop_ruleset(ruleset: str) -> None:
        """Require exactly three empty base chains, each with its own drop policy.

        Checking for the words "chain input" and "policy drop" anywhere in the
        ruleset is insufficient: one chain could allow traffic while another
        chain supplies the drop-policy text. Extra rules are rejected too.
        """
        matches = re.findall(
            r"\bchain\s+(input|output|forward)\s*\{([^{}]*)\}",
            ruleset,
            flags=re.DOTALL,
        )
        all_chain_names = re.findall(r"\bchain\s+([A-Za-z0-9_]+)\s*\{", ruleset)
        names = [name for name, _ in matches]
        if (
            len(matches) != 3
            or set(names) != {"input", "output", "forward"}
            or sorted(all_chain_names) != ["forward", "input", "output"]
        ):
            raise LinuxIsolationError("Network namespace default-drop policy readback failed.")

        for name, body in matches:
            remaining = body
            hook = re.compile(
                rf"\btype\s+filter\s+hook\s+{name}\s+priority\s+(?:0|filter)\s*;"
            )
            policy = re.compile(r"\bpolicy\s+drop\s*;")
            if len(hook.findall(remaining)) != 1 or len(policy.findall(remaining)) != 1:
                raise LinuxIsolationError("Network namespace default-drop policy readback failed.")
            remaining = hook.sub("", remaining, count=1)
            remaining = policy.sub("", remaining, count=1)
            if remaining.strip():
                raise LinuxIsolationError("Unexpected nftables rule in deny-all namespace.")

    def terminate(self, boundary: Boundary) -> None:
        """Kill the complete attempt cgroup tree and verify emptiness before removal."""
        current = self._active.get(boundary.attempt_id)
        if current != boundary:
            raise LinuxIsolationError("Boundary identity is not owned by this manager instance.")
        cgroup = Path(boundary.cgroup_path)
        kill_path = str(cgroup / "cgroup.kill")
        events_path = str(cgroup / "cgroup.events")
        procs_path = str(cgroup / "cgroup.procs")
        if not self.exists(kill_path):
            raise LinuxIsolationError("Kernel cgroup.kill disappeared; refusing unverified teardown.")
        try:
            # cgroup.kill is root-only host control. It kills all processes in
            # this cgroup and descendants, including fork races and migrations.
            self.write_text(kill_path, "1")
        except OSError as exc:
            raise LinuxIsolationError("Kernel could not kill the complete attempt cgroup tree.") from exc
        deadline = self.monotonic() + self.kill_timeout_seconds
        while True:
            try:
                event_values = {}
                for line in self.read_text(events_path).splitlines():
                    fields = line.split()
                    if len(fields) == 2:
                        event_values[fields[0]] = fields[1]
                procs = self.read_text(procs_path).strip()
            except OSError as exc:
                raise LinuxIsolationError("Cannot verify cgroup kill completion.") from exc
            if event_values.get("populated") == "0" and not procs:
                break
            if self.monotonic() >= deadline:
                raise LinuxIsolationError("Attempt cgroup remained populated after bounded cgroup.kill.")
            self.sleep(min(0.05, max(0.0, deadline - self.monotonic())))
        self._command(["/usr/sbin/ip", "netns", "exec", boundary.netns_name, "/usr/sbin/nft", "delete", "table", "inet", boundary.nft_table])
        self._command(["/usr/sbin/ip", "netns", "del", boundary.netns_name])
        Path(boundary.cgroup_path).rmdir()
        del self._active[boundary.attempt_id]

    def observe_local_state(self, boundary: Boundary) -> dict[str, Any]:
        """Return local observations only; not an independent teardown attestation."""
        cgroup = Path(boundary.cgroup_path)
        try:
            processes = self.read_text(str(cgroup / "cgroup.procs")).split()
        except OSError:
            processes = []
        return {
            "attempt_id": boundary.attempt_id,
            "cgroup_exists": cgroup.exists(),
            "cgroup_processes": processes,
            "netns_exists": self.exists(str(self.netns_root / boundary.netns_name)),
            "independent": False,
            "qualified": False,
        }
