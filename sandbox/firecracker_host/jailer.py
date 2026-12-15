"""Dedicated-host Firecracker jailer process control.

This is a host-side primitive, not a complete HostBackend. It deliberately
requires an administrator-provisioned Firecracker binary, jailer binary,
kernel, rootfs, delegated cgroup parent, and network namespace. It never runs
guest code outside the jailer and never treats process exit as teardown proof.
"""
from __future__ import annotations

import os
import re
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class JailerError(RuntimeError):
    """Firecracker could not be launched or stopped safely."""


_ID = re.compile(r"^[a-z0-9][a-z0-9-]{0,47}$")


@dataclass(frozen=True)
class JailerConfig:
    jailer_path: str
    firecracker_path: str
    chroot_base: str
    cgroup_parent: str
    cgroup_root: str
    netns_root: str
    netns_name: str
    uid: int
    gid: int
    kernel_image: str
    rootfs_image: str
    vcpu_count: int
    memory_mib: int
    boot_args: str
    startup_timeout_seconds: int = 15

    def validate(self, attempt_id: str) -> None:
        if not _ID.fullmatch(attempt_id):
            raise JailerError("Invalid attempt identity.")
        if os.geteuid() != 0:
            raise JailerError("Jailer controller must run as the dedicated root host service.")
        for path in (self.jailer_path, self.firecracker_path, self.kernel_image, self.rootfs_image):
            p = Path(path)
            if not p.is_absolute() or not p.is_file() or p.is_symlink():
                raise JailerError("Required host executable or immutable guest image is unavailable.")
        for path in (self.chroot_base, self.cgroup_parent, self.cgroup_root, self.netns_root):
            p = Path(path)
            if not p.is_absolute() or not p.is_dir() or p.is_symlink():
                raise JailerError("Required administrator-provisioned host directory is unavailable.")
        if Path(self.cgroup_root) != Path("/sys/fs/cgroup") or not Path(self.cgroup_parent).is_relative_to(Path(self.cgroup_root)):\n            raise JailerError("Cgroup parent must be beneath the configured cgroup-v2 mount.")\n        if not _ID.fullmatch(self.netns_name):
            raise JailerError("Invalid network namespace identity.")
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (self.uid, self.gid, self.vcpu_count, self.memory_mib)):
            raise JailerError("Jailer numeric configuration is invalid.")
        if self.uid <= 0 or self.gid <= 0 or not 1 <= self.vcpu_count <= 16 or not 128 <= self.memory_mib <= 16384:
            raise JailerError("Jailer configuration exceeds hard resource bounds.")
        if not self.boot_args or len(self.boot_args) > 2048 or "\x00" in self.boot_args:
            raise JailerError("Guest boot arguments are invalid.")


@dataclass
class JailedVM:
    attempt_id: str
    process: subprocess.Popen
    api_socket: str
    jail_root: str
    cgroup_path: str
    started_monotonic: float


class JailerProcess:
    """Launch only through Firecracker jailer with cgroup-v2 and netns binding."""

    def __init__(self, config: JailerConfig, *, popen: Callable = subprocess.Popen,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.config = config
        self._popen = popen
        self._monotonic = monotonic
        self._sleep = sleep

    def launch(self, attempt_id: str) -> JailedVM:
        cfg = self.config
        cfg.validate(attempt_id)
        jail_root = str(Path(cfg.chroot_base) / attempt_id)
        cgroup = str(Path(cfg.cgroup_parent) / attempt_id)
        api_socket = str(Path(jail_root) / "run" / "firecracker.socket")
        if Path(jail_root).exists() or Path(cgroup).exists():
            raise JailerError("Attempt jail or cgroup already exists; refusing identity reuse.")
        # Firecracker jailer creates the per-VM chroot and places the process
        # in the named delegated cgroup before exec. No shell or mission input
        # is interpolated into this argv.
        argv = [
            cfg.jailer_path, "--id", attempt_id, "--exec-file", cfg.firecracker_path,
            "--uid", str(cfg.uid), "--gid", str(cfg.gid),
            "--chroot-base-dir", cfg.chroot_base,
            "--cgroup-version", "2", "--cgroup", cgroup,
            "--netns", cfg.netns_name,
            "--", "--api-sock", "/run/firecracker.socket",
        ]
        try:
            proc = self._popen(
                argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, close_fds=True, start_new_session=True,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"},
            )
        except Exception as exc:
            raise JailerError("Firecracker jailer could not be started.") from exc
        deadline = self._monotonic() + cfg.startup_timeout_seconds
        while self._monotonic() < deadline:
            if proc.poll() is not None:
                raise JailerError("Firecracker jailer exited during startup.")
            if Path(api_socket).exists():
                st = Path(api_socket).stat()
                if not __import__("stat").S_ISSOCK(st.st_mode):
                    self.stop(proc)
                    raise JailerError("Firecracker API endpoint is not a Unix socket.")
                return JailedVM(attempt_id, proc, api_socket, jail_root, cgroup, self._monotonic())
            self._sleep(0.05)
        self.stop(proc)
        raise JailerError("Firecracker API socket did not become ready before the startup deadline.")

    @staticmethod
    def stop(vm_or_process: JailedVM | subprocess.Popen, *, grace_seconds: float = 2.0) -> None:
        proc = vm_or_process.process if isinstance(vm_or_process, JailedVM) else vm_or_process
        if proc.poll() is not None:
            return
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        try:
            proc.wait(timeout=grace_seconds)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            proc.wait(timeout=grace_seconds)
        except subprocess.TimeoutExpired as exc:
            raise JailerError("Firecracker jailer process survived forced termination.") from exc
