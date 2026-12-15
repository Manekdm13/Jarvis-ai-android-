"""Create bounded per-attempt ext4 workspace and output disks for Firecracker."""
from __future__ import annotations

import os
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Callable


class GuestDiskError(RuntimeError):
    """A per-attempt guest data disk could not be built safely."""


@dataclass(frozen=True)
class GuestDisks:
    workspace_image: str
    output_image: str
    workspace_bytes: int


def _workspace_size(root: Path, *, max_bytes: int) -> int:
    total = 0
    for current, dirs, files in os.walk(root, followlinks=False):
        current_path = Path(current)
        for name in dirs:
            path = current_path / name
            info = path.lstat()
            if not stat.S_ISDIR(info.st_mode):
                raise GuestDiskError("Workspace contains a non-directory path component.")
        for name in files:
            path = current_path / name
            info = path.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                raise GuestDiskError("Workspace may contain only single-link regular files.")
            total += info.st_size
            if total > max_bytes:
                raise GuestDiskError("Workspace exceeds the hard guest disk content budget.")
    return total


class GuestDiskBuilder:
    """Build isolated ext4 block images; never execute workspace content."""

    def __init__(
        self,
        *,
        mkfs_binary: str = "/usr/sbin/mke2fs",
        truncate_binary: str = "/usr/bin/truncate",
        runner: Callable = subprocess.run,
        expected_owner_uid: int = 0,
        max_workspace_bytes: int = 512 * 1024 * 1024,
        output_size_mib: int = 64,
    ):
        if not os.path.isabs(mkfs_binary) or not os.path.isabs(truncate_binary):
            raise ValueError("Guest disk builder binaries must be absolute paths.")
        if not 1 <= output_size_mib <= 256:
            raise ValueError("Guest output disk size is outside hard bounds.")
        self.mkfs_binary = mkfs_binary
        self.truncate_binary = truncate_binary
        self.runner = runner
        self.expected_owner_uid = expected_owner_uid
        self.max_workspace_bytes = max_workspace_bytes
        self.output_size_mib = output_size_mib

    def _run(self, argv: list[str]) -> None:
        try:
            self.runner(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True,
                check=True,
                timeout=120,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"},
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise GuestDiskError("Guest disk image tooling failed.") from exc

    def build(self, *, staged_workspace: str, attempt_directory: str) -> GuestDisks:
        workspace = Path(staged_workspace)
        destination = Path(attempt_directory)
        for path in (workspace, destination):
            if not path.is_absolute() or path.is_symlink():
                raise GuestDiskError("Guest disk paths must be absolute real paths.")
            try:
                if path != path.resolve(strict=True):
                    raise GuestDiskError("Guest disk path contains a symlink or non-canonical component.")
            except OSError as exc:
                raise GuestDiskError("Guest disk path does not exist.") from exc
            info = path.stat(follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode) or info.st_uid != self.expected_owner_uid:
                raise GuestDiskError("Guest disk directories have an invalid type or owner.")
        if stat.S_IMODE(destination.stat().st_mode) & 0o077:
            raise GuestDiskError("Attempt image directory must be private.")
        content_bytes = _workspace_size(workspace, max_bytes=self.max_workspace_bytes)
        workspace_mib = max(64, ((content_bytes * 5 // 4 + (1024 * 1024 - 1)) // (1024 * 1024)))
        workspace_mib = ((workspace_mib + 63) // 64) * 64
        if workspace_mib > 768:
            raise GuestDiskError("Workspace disk size exceeds the hard image budget.")

        workspace_image = destination / "workspace-drive"
        output_image = destination / "output-drive"
        created: list[Path] = []
        try:
            for path in (workspace_image, output_image):
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
                os.close(fd)
                created.append(path)
            self._run([self.truncate_binary, "-s", f"{workspace_mib}M", str(workspace_image)])
            accessible_dirs = [workspace]
            for current, dirs, _files in os.walk(workspace, followlinks=False):
                accessible_dirs.extend(Path(current) / name for name in dirs)
            for directory in accessible_dirs:
                os.chmod(directory, 0o755, follow_symlinks=False)
            try:
                self._run([
                    self.mkfs_binary, "-q", "-F", "-t", "ext4", "-b", "4096",
                    "-O", "^has_journal", "-d", str(workspace), str(workspace_image),
                ])
            finally:
                for directory in reversed(accessible_dirs):
                    os.chmod(directory, 0o700, follow_symlinks=False)
            self._run([self.truncate_binary, "-s", f"{self.output_size_mib}M", str(output_image)])
            self._run([
                self.mkfs_binary, "-q", "-F", "-t", "ext4", "-b", "4096",
                "-O", "^has_journal", "-E", "root_owner=10001:10001",
                str(output_image),
            ])
            for path in created:
                os.chmod(path, 0o440, follow_symlinks=False)
                if path.is_symlink() or not path.is_file():
                    raise GuestDiskError("Guest disk artifact changed during creation.")
            return GuestDisks(str(workspace_image), str(output_image), content_bytes)
        except Exception:
            for path in created:
                try:
                    path.unlink()
                except OSError:
                    pass
            raise
