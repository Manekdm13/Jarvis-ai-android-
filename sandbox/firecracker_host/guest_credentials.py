"""Build an ephemeral, read-only guest TLS credential disk from an injected issuer.

Private keys are supplied per attempt by a trusted host-side credential provider;
they are never baked into the immutable guest image or written into repository
workspaces. The image is deleted with the attempt after independently verified
teardown.
"""
from __future__ import annotations

import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Mapping


class GuestCredentialError(RuntimeError):
    """Per-attempt guest mTLS credentials could not be provisioned safely."""


_REQUIRED = {
    "guest.crt": b"-----BEGIN CERTIFICATE-----",
    "guest.key": (
        b"-----BEGIN PRIVATE KEY-----",
        b"-----BEGIN RSA PRIVATE KEY-----",
        b"-----BEGIN EC PRIVATE KEY-----",
    ),
    "host-ca.crt": b"-----BEGIN CERTIFICATE-----",
    "host-client.crt": b"-----BEGIN CERTIFICATE-----",
}
_MAX_CREDENTIAL_BYTES = 64 * 1024


class GuestCredentialDiskBuilder:
    """Create one private ext4 credential image for one Firecracker attempt."""

    def __init__(
        self,
        *,
        credential_provider: Callable[[object], Mapping[str, bytes]],
        mkfs_binary: str = "/usr/sbin/mke2fs",
        truncate_binary: str = "/usr/bin/truncate",
        runner: Callable = subprocess.run,
        expected_owner_uid: int = 0,
        guest_uid: int = 10001,
        guest_gid: int = 10001,
        image_size_mib: int = 8,
    ):
        if not callable(credential_provider):
            raise ValueError("A trusted per-attempt credential provider is mandatory.")
        if not os.path.isabs(mkfs_binary) or not os.path.isabs(truncate_binary):
            raise ValueError("Credential disk tools must use absolute paths.")
        if any(isinstance(value, bool) or not isinstance(value, int) or value <= 0
               for value in (guest_uid, guest_gid)):
            raise ValueError("Guest credential ownership must use positive numeric IDs.")
        if not 2 <= image_size_mib <= 32:
            raise ValueError("Credential disk size is outside hard bounds.")
        self.credential_provider = credential_provider
        self.mkfs_binary = mkfs_binary
        self.truncate_binary = truncate_binary
        self.runner = runner
        self.expected_owner_uid = expected_owner_uid
        self.guest_uid = guest_uid
        self.guest_gid = guest_gid
        self.image_size_mib = image_size_mib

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
            raise GuestCredentialError("Credential image tooling failed.") from exc

    def build(self, *, request: object, attempt_directory: str) -> str:
        destination = Path(attempt_directory)
        if not destination.is_absolute() or destination.is_symlink():
            raise GuestCredentialError("Credential destination must be an absolute real directory.")
        try:
            if destination != destination.resolve(strict=True):
                raise GuestCredentialError("Credential destination is not canonical.")
        except OSError as exc:
            raise GuestCredentialError("Credential destination does not exist.") from exc
        info = destination.stat(follow_symlinks=False)
        if (not stat.S_ISDIR(info.st_mode) or info.st_uid != self.expected_owner_uid
                or stat.S_IMODE(info.st_mode) & 0o077):
            raise GuestCredentialError("Credential destination must be privately owned by the host service.")

        try:
            supplied = self.credential_provider(request)
        except Exception as exc:
            raise GuestCredentialError("Trusted credential provider failed.") from exc
        if not isinstance(supplied, Mapping) or set(supplied) != set(_REQUIRED):
            raise GuestCredentialError("Credential provider returned an unexpected credential set.")

        validated: dict[str, bytes] = {}
        for name, marker in _REQUIRED.items():
            value = supplied[name]
            if not isinstance(value, bytes) or not 1 <= len(value) <= _MAX_CREDENTIAL_BYTES or b"\x00" in value:
                raise GuestCredentialError("Credential material is empty, oversized, or not bytes.")
            markers = marker if isinstance(marker, tuple) else (marker,)
            if not any(value.lstrip().startswith(prefix) for prefix in markers):
                raise GuestCredentialError("Credential material has an unexpected PEM type.")
            validated[name] = value

        image = destination / "credentials-drive"
        temp_dir: Path | None = None
        fd = None
        try:
            fd = os.open(image, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            os.close(fd)
            fd = None
            temp_dir = Path(tempfile.mkdtemp(prefix=".credentials-", dir=str(destination)))
            os.chmod(temp_dir, 0o700)
            for name, value in validated.items():
                path = temp_dir / name
                mode = 0o400 if name == "guest.key" else 0o444
                file_fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
                try:
                    os.fchmod(file_fd, mode)
                    os.fchown(file_fd, self.guest_uid, self.guest_gid)
                    with os.fdopen(file_fd, "wb", closefd=False) as stream:
                        stream.write(value)
                        stream.flush()
                        os.fsync(stream.fileno())
                finally:
                    os.close(file_fd)
            os.chown(temp_dir, self.guest_uid, self.guest_gid)
            os.chmod(temp_dir, 0o500)
            self._run([self.truncate_binary, "-s", f"{self.image_size_mib}M", str(image)])
            self._run([
                self.mkfs_binary, "-q", "-F", "-t", "ext4", "-b", "4096",
                "-O", "^has_journal", "-E", f"root_owner={self.guest_uid}:{self.guest_gid}",
                "-d", str(temp_dir), str(image),
            ])
            os.chmod(image, 0o440, follow_symlinks=False)
            if image.is_symlink() or not image.is_file():
                raise GuestCredentialError("Credential image changed during creation.")
            return str(image)
        except Exception:
            try:
                image.unlink()
            except OSError:
                pass
            raise
        finally:
            if fd is not None:
                os.close(fd)
            if temp_dir is not None:
                # The credential tree is deliberately made read-only for the
                # guest image builder. Restore owner write permission before
                # host-side cleanup so read-only directory modes do not leave
                # private key material stranded in the attempt directory.
                try:
                    os.chmod(temp_dir, 0o700, follow_symlinks=False)
                except OSError:
                    pass
                shutil.rmtree(temp_dir, ignore_errors=True)
