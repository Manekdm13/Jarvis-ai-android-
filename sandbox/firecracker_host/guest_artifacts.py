"""Verify the pinned kernel/rootfs manifest before staging a guest VM."""
from __future__ import annotations

import hashlib
import hmac
import os
import stat
from pathlib import Path


class GuestArtifactError(RuntimeError):
    """Guest image artifacts do not match their pinned manifest."""


def _open_regular(path: str | os.PathLike[str]) -> int:
    value = Path(path)
    if not value.is_absolute() or value.is_symlink():
        raise GuestArtifactError("Guest artifact paths must be absolute regular files.")
    try:
        fd = os.open(value, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_size <= 0:
            os.close(fd)
            raise GuestArtifactError("Guest artifact is not a non-empty regular file.")
        return fd
    except OSError as exc:
        raise GuestArtifactError("Guest artifact could not be opened safely.") from exc


def _digest_fd(fd: int) -> str:
    digest = hashlib.sha256()
    os.lseek(fd, 0, os.SEEK_SET)
    while True:
        chunk = os.read(fd, 1024 * 1024)
        if not chunk:
            break
        digest.update(chunk)
    os.lseek(fd, 0, os.SEEK_SET)
    return digest.hexdigest()


def verify_guest_artifacts(
    *, kernel_path: str | os.PathLike[str],
    rootfs_path: str | os.PathLike[str],
    initrd_path: str | os.PathLike[str],
    manifest_path: str | os.PathLike[str],
) -> dict[str, str]:
    """Verify exact SHA256SUMS entries for vmlinux and rootfs.ext4."""
    manifest_fd = _open_regular(manifest_path)
    kernel_fd = initrd_fd = rootfs_fd = -1
    try:
        manifest_info = os.fstat(manifest_fd)
        if manifest_info.st_size > 1024:
            raise GuestArtifactError("Guest artifact manifest exceeds its size budget.")
        raw = os.read(manifest_fd, 1025)
        try:
            lines = raw.decode("ascii").splitlines()
        except UnicodeError as exc:
            raise GuestArtifactError("Guest artifact manifest is not ASCII.") from exc
        expected: dict[str, str] = {}
        for line in lines:
            if len(line) < 67 or line[64:66] != "  ":
                raise GuestArtifactError("Guest artifact manifest has invalid formatting.")
            digest, name = line[:64], line[66:]
            if name not in {"vmlinux", "initrd.img", "rootfs.ext4"} or name in expected:
                raise GuestArtifactError("Guest artifact manifest has unexpected or duplicate entries.")
            if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
                raise GuestArtifactError("Guest artifact manifest contains an invalid SHA-256 digest.")
            expected[name] = digest
        if set(expected) != {"vmlinux", "initrd.img", "rootfs.ext4"}:
            raise GuestArtifactError("Guest artifact manifest must pin exactly kernel, initramfs and rootfs.")
        kernel_fd = _open_regular(kernel_path)
        initrd_fd = _open_regular(initrd_path)
        rootfs_fd = _open_regular(rootfs_path)
        actual = {
            "vmlinux": _digest_fd(kernel_fd),
            "initrd.img": _digest_fd(initrd_fd),
            "rootfs.ext4": _digest_fd(rootfs_fd),
        }
        for name in expected:
            if not hmac.compare_digest(expected[name], actual[name]):
                raise GuestArtifactError(f"Guest artifact digest mismatch: {name}.")
        return actual
    finally:
        for fd in (manifest_fd, kernel_fd, initrd_fd, rootfs_fd):
            if fd >= 0:
                os.close(fd)
