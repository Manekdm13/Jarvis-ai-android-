"""Dedicated-host Firecracker jailer process control.

The jailer is launched only after an administrator has provisioned the cgroup,
network namespace, binaries, kernel, and rootfs. This module stages immutable
images inside the jailer chroot before launch and never executes guest code on
the host. Process exit is not teardown proof.
"""
from __future__ import annotations

import hashlib
import os
import re
import signal
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .guest_artifacts import GuestArtifactError, verify_guest_artifacts


class JailerError(RuntimeError):
    """Firecracker could not be launched or stopped safely."""


def require_root_owned_path_chain(directory: Path) -> None:
    """Reject replaceable parent directories for every jailer input path."""
    current = directory
    while True:
        try:
            info = current.stat(follow_symlinks=False)
        except OSError as exc:
            raise JailerError("Jailer input parent directory is unavailable.") from exc
        if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
                or info.st_uid != 0
                or stat.S_IMODE(info.st_mode) & (stat.S_IWGRP | stat.S_IWOTH)):
            raise JailerError(
                "Every jailer input parent must be a real root-owned directory not writable by group or other."
            )
        if current == current.parent:
            break
        current = current.parent


def require_observer_traversable_chroot(path: str) -> None:
    """Allow the separate observer to stat the exact jail path without listing it."""
    root = Path(path)
    try:
        info = root.stat(follow_symlinks=False)
    except OSError as exc:
        raise JailerError("Chroot base cannot be inspected by the separate observer.") from exc
    if (not stat.S_ISDIR(info.st_mode) or stat.S_ISLNK(info.st_mode)
            or info.st_uid != 0 or not info.st_mode & stat.S_IXOTH
            or info.st_mode & (stat.S_IWGRP | stat.S_IWOTH)):
        raise JailerError(
            "Chroot base must be root-owned, non-writable, and world-searchable so the observer can stat jail roots."
        )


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
    initrd_image: str
    rootfs_image: str
    image_manifest: str
    vcpu_count: int
    memory_mib: int
    boot_args: str
    workspace_image: str | None = None
    output_image: str | None = None
    credentials_image: str | None = None
    startup_timeout_seconds: int = 15

    def validate(self, attempt_id: str) -> None:
        if not _ID.fullmatch(attempt_id):
            raise JailerError("Invalid attempt identity.")
        if os.geteuid() != 0:
            raise JailerError("Jailer controller must run as the dedicated root host service.")
        for path in (self.jailer_path, self.firecracker_path, self.kernel_image, self.initrd_image, self.rootfs_image, self.image_manifest, self.workspace_image, self.output_image, self.credentials_image):
            if path is None:
                raise JailerError("Per-attempt workspace, output, and credential images must be provisioned before VM launch.")
            p = Path(path)
            if not p.is_absolute() or not p.is_file() or p.is_symlink():
                raise JailerError("Required host executable or immutable guest image is unavailable.")
            require_root_owned_path_chain(p.parent)
            info = p.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise JailerError("Host binaries and guest images must be root-owned and not group/world writable.")
        try:
            verify_guest_artifacts(
                kernel_path=self.kernel_image,
                rootfs_path=self.rootfs_image,
                initrd_path=self.initrd_image,
                manifest_path=self.image_manifest,
            )
        except GuestArtifactError as exc:
            raise JailerError("Pinned guest kernel/rootfs manifest verification failed.") from exc
        for path in (self.chroot_base, self.cgroup_parent, self.cgroup_root, self.netns_root):
            p = Path(path)
            if not p.is_absolute() or not p.is_dir() or p.is_symlink():
                raise JailerError("Required administrator-provisioned host directory is unavailable.")
            info = p.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                raise JailerError("Host runtime directories must be root-owned and not group/world writable.")
        require_observer_traversable_chroot(self.chroot_base)
        root = Path(self.cgroup_root)
        parent = Path(self.cgroup_parent)
        if root != Path("/sys/fs/cgroup") or not parent.is_relative_to(root):
            raise JailerError("Cgroup parent must be beneath the configured cgroup-v2 mount.")
        if not _ID.fullmatch(self.netns_name):
            raise JailerError("Invalid network namespace identity.")
        if any(isinstance(v, bool) or not isinstance(v, int) for v in (self.uid, self.gid, self.vcpu_count, self.memory_mib)):
            raise JailerError("Jailer numeric configuration is invalid.")
        if self.uid <= 0 or self.gid <= 0 or not 1 <= self.vcpu_count <= 16 or not 128 <= self.memory_mib <= 16384:
            raise JailerError("Jailer configuration exceeds hard resource bounds.")
        if not self.boot_args or len(self.boot_args) > 2048 or "\\x00" in self.boot_args:
            raise JailerError("Guest boot arguments are invalid.")
        boot_tokens = set(self.boot_args.split())
        if not {"root=/dev/vda", "ro", "console=ttyS0"}.issubset(boot_tokens):
            raise JailerError("Guest boot arguments must select the read-only virtio root disk and serial console.")
        if isinstance(self.startup_timeout_seconds, bool) or not isinstance(self.startup_timeout_seconds, int) or not 1 <= self.startup_timeout_seconds <= 60:
            raise JailerError("Jailer startup timeout is outside hard bounds.")


@dataclass
class JailedVM:
    attempt_id: str
    process: subprocess.Popen
    api_socket: str
    jail_root: str
    cgroup_path: str
    started_monotonic: float
    process_start_time_ticks: int
    mount_namespace_inode: int


class JailerProcess:
    """Launch through Firecracker jailer with pre-created cgroup-v2 and netns."""

    def __init__(self, config: JailerConfig, *, popen: Callable = subprocess.Popen,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep,
        proc_root: str = "/proc"):
        self.config = config
        self._popen = popen
        self._monotonic = monotonic
        self._sleep = sleep
        self._proc_root = Path(proc_root)

    def _process_start_time_ticks(self, pid: int) -> int:
        if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
            raise JailerError("Firecracker process PID is invalid.")
        try:
            raw = (self._proc_root / str(pid) / "stat").read_text(encoding="ascii")
        except OSError as exc:
            raise JailerError("Cannot capture Firecracker process start-time identity.") from exc
        # comm is parenthesized and may contain spaces or ')' characters. The
        # final ')' separates it from fields beginning at field 3 (state).
        close = raw.rfind(")")
        if close < 0:
            raise JailerError("Kernel process stat record is malformed.")
        fields = raw[close + 1:].split()
        # starttime is field 22; fields[0] is field 3 (state).
        if len(fields) <= 19:
            raise JailerError("Kernel process stat record lacks start-time ticks.")
        try:
            ticks = int(fields[19], 10)
        except ValueError as exc:
            raise JailerError("Kernel process start-time ticks are malformed.") from exc
        if ticks <= 0:
            raise JailerError("Kernel process start-time ticks are invalid.")
        return ticks

    def _process_namespace_inode(self, pid: int, namespace: str) -> int:
        if (isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0
                or namespace not in {"mnt", "net"}):
            raise JailerError("Process namespace identity request is invalid.")
        try:
            target = os.readlink(self._proc_root / str(pid) / "ns" / namespace)
        except OSError as exc:
            raise JailerError("Cannot capture Firecracker process namespace identity.") from exc
        match = re.fullmatch(rf"{namespace}:\\[(\\d+)\\]", target)
        if match is None:
            raise JailerError("Kernel process namespace handle is malformed.")
        inode = int(match.group(1), 10)
        if inode <= 0:
            raise JailerError("Kernel process namespace inode is invalid.")
        return inode

    @staticmethod
    def _stage_image(source: str, destination: Path, uid: int, gid: int, *, read_only: bool = True) -> str:
        """Copy a root-owned immutable image into the jail without following links."""
        source_fd = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        target_fd = -1
        digest = hashlib.sha256()
        try:
            source_stat = os.fstat(source_fd)
            if not stat.S_ISREG(source_stat.st_mode) or source_stat.st_uid != 0 or source_stat.st_mode & 0o022:
                raise JailerError("Guest image source changed or is not trusted.")
            target_fd = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o400)
            while True:
                chunk = os.read(source_fd, 1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
                view = memoryview(chunk)
                while view:
                    written = os.write(target_fd, view)
                    if written <= 0:
                        raise JailerError("Short write while staging guest image.")
                    view = view[written:]
            os.fsync(target_fd)
            os.fchown(target_fd, uid, gid)
            os.fchmod(target_fd, 0o440 if read_only else 0o600)
            if os.fstat(source_fd).st_ino != source_stat.st_ino or os.fstat(source_fd).st_size != source_stat.st_size:
                raise JailerError("Guest image changed while being staged.")
            return digest.hexdigest()
        except Exception:
            try:
                os.unlink(destination)
            except OSError:
                pass
            raise
        finally:
            if target_fd >= 0:
                os.close(target_fd)
            os.close(source_fd)

    def paths_for_attempt(self, attempt_id: str) -> dict[str, str]:
        if not _ID.fullmatch(attempt_id):
            raise JailerError("Invalid attempt identity.")
        cfg = self.config
        jail_dir = Path(cfg.chroot_base) / Path(cfg.firecracker_path).name / attempt_id
        jail_root = jail_dir / "root"
        cgroup = Path(cfg.cgroup_parent) / attempt_id
        try:
            cgroup_relative = cgroup.relative_to(Path(cfg.cgroup_root)).as_posix()
        except ValueError as exc:
            raise JailerError("Attempt cgroup is outside the unified cgroup mount.") from exc
        netns_path = Path(cfg.netns_root) / cfg.netns_name
        return {
            "jail_dir": str(jail_dir), "jail_root": str(jail_root),
            "cgroup_path": str(cgroup), "cgroup_relative": cgroup_relative,
            "netns_path": str(netns_path),
            "api_socket": str(jail_root / "firecracker.socket"),
        }

    def build_argv(self, attempt_id: str) -> list[str]:
        if not _ID.fullmatch(attempt_id):
            raise JailerError("Invalid attempt identity.")
        cfg = self.config
        paths = self.paths_for_attempt(attempt_id)
        return [
            cfg.jailer_path, "--id", attempt_id, "--exec-file", cfg.firecracker_path,
            "--uid", str(cfg.uid), "--gid", str(cfg.gid),
            "--chroot-base-dir", cfg.chroot_base,
            "--cgroup-version", "2", "--parent-cgroup", paths["cgroup_relative"],
            "--netns", paths["netns_path"],
            "--", "--api-sock", "firecracker.socket",
        ]

    def launch(self, attempt_id: str) -> JailedVM:
        cfg = self.config
        cfg.validate(attempt_id)
        paths = self.paths_for_attempt(attempt_id)
        jail_dir = Path(paths["jail_dir"])
        jail_root = Path(paths["jail_root"])
        cgroup = Path(paths["cgroup_path"])
        netns_path = Path(paths["netns_path"])
        api_socket = paths["api_socket"]

        # LinuxResourceManager owns creation and limit readback. The jailer must
        # join that exact pre-created leaf cgroup; it must never create a second,
        # unbounded cgroup or silently run outside the approved boundary.
        if not cgroup.is_dir() or cgroup.is_symlink():
            raise JailerError("The pre-created attempt cgroup is missing.")
        try:
            if (cgroup / "cgroup.procs").read_text(encoding="ascii").strip():
                raise JailerError("Attempt cgroup is not empty before VM launch.")
        except OSError as exc:
            raise JailerError("Cannot verify the pre-created attempt cgroup.") from exc
        if not netns_path.exists() or netns_path.is_symlink():
            raise JailerError("The pre-created attempt network namespace is missing.")
        if jail_dir.exists() or jail_dir.is_symlink():
            raise JailerError("Attempt jail already exists; refusing identity reuse.")

        try:
            jail_root.mkdir(parents=True, mode=0o700)
            self._stage_image(cfg.kernel_image, jail_root / "kernel", cfg.uid, cfg.gid)
            self._stage_image(cfg.initrd_image, jail_root / "initrd", cfg.uid, cfg.gid)
            self._stage_image(cfg.rootfs_image, jail_root / "rootfs", cfg.uid, cfg.gid)
            self._stage_image(cfg.workspace_image, jail_root / "workspace-drive", cfg.uid, cfg.gid)
            self._stage_image(cfg.output_image, jail_root / "output-drive", cfg.uid, cfg.gid, read_only=False)
            self._stage_image(cfg.credentials_image, jail_root / "credentials-drive", cfg.uid, cfg.gid)
        except Exception as exc:
            raise JailerError("Guest image staging failed closed.") from exc

        # Firecracker jailer expects --parent-cgroup to be relative to the
        # unified cgroup mount, and --netns to be a namespace-handle path.
        argv = self.build_argv(attempt_id)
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
                if not stat.S_ISSOCK(st.st_mode):
                    self.stop(proc)
                    raise JailerError("Firecracker API endpoint is not a Unix socket.")
                try:
                    start_ticks = self._process_start_time_ticks(proc.pid)
                    mount_namespace_inode = self._process_namespace_inode(proc.pid, "mnt")
                except Exception:
                    self.stop(proc)
                    raise
                return JailedVM(
                    attempt_id, proc, api_socket, str(jail_root), str(cgroup),
                    self._monotonic(), start_ticks, mount_namespace_inode,
                )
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
