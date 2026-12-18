#!/usr/bin/env python3
"""Build a hash-pinned, read-only Firecracker guest image pair.

This tool does not fetch inputs or provision a host. It consumes an administrator-
prepared kernel and minimal rootfs, verifies their pinned hashes and filesystem
shape, creates an ext4 rootfs image, and emits an immutable build manifest.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import subprocess
import uuid
from pathlib import Path
from typing import Any


class GuestImageBuildError(RuntimeError):
    pass


_FORBIDDEN = {".ssh", ".aws", ".azure", ".config", ".env", "id_rsa", "id_ed25519",
              "authorized_keys", "credentials", "secrets"}
_FORBIDDEN_SUFFIXES = (".pem", ".key", ".p12", ".pfx", ".keystore", ".jks")
_MAX_ROOTFS_ENTRIES = 20_000
_MAX_ROOTFS_BYTES = 2 * 1024**3
_MAX_KERNEL_BYTES = 1024**3
_MAX_HASHED_FILE_BYTES = 4 * 1024**3


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1
                or info.st_size > _MAX_HASHED_FILE_BYTES):
            raise GuestImageBuildError("Pinned kernel or rootfs file is not a bounded regular single-link file.")
        while True:
            chunk = os.read(fd, 1024 * 1024)
            if not chunk:
                break
            digest.update(chunk)
    finally:
        os.close(fd)
    return digest.hexdigest()


def rootfs_tree_digest(root: Path) -> str:
    """Hash a bounded rootfs tree, allowing only safe relative symlinks."""
    if root.is_symlink() or not root.is_dir():
        raise GuestImageBuildError("Rootfs source must be a real directory.")
    root_info = root.stat(follow_symlinks=False)
    if stat.S_IMODE(root_info.st_mode) & 0o077:
        raise GuestImageBuildError("Rootfs source root must be private (mode 0700).")
    entries = sorted(root.rglob("*"), key=lambda item: item.relative_to(root).as_posix())
    if len(entries) > _MAX_ROOTFS_ENTRIES:
        raise GuestImageBuildError("Rootfs contains too many entries.")
    digest = hashlib.sha256()
    found_init = False
    found_agent = False
    found_python = False
    found_node = False
    found_guest_modules: set[str] = set()
    total_bytes = 0
    for path in entries:
        relative = path.relative_to(root).as_posix()
        info = path.lstat()
        mode = stat.S_IMODE(info.st_mode)
        if not path.is_symlink() and (mode & 0o022 or info.st_mode & (stat.S_ISUID | stat.S_ISGID)):
            raise GuestImageBuildError("Rootfs entries must not be group/world writable or set-id.")
        lowered = [part.casefold() for part in relative.split("/")]
        if any(part in _FORBIDDEN or part.startswith(".env.") for part in lowered):
            raise GuestImageBuildError("Rootfs contains a forbidden credential path.")
        if lowered[-1].endswith(_FORBIDDEN_SUFFIXES):
            raise GuestImageBuildError("Rootfs contains a private-key or keystore file.")
        if stat.S_ISDIR(info.st_mode):
            kind = b"D"
            content_digest = b""
            size = 0
        elif stat.S_ISLNK(info.st_mode):
            target = os.readlink(path)
            if os.path.isabs(target) or any(part == ".." for part in target.split("/")):
                raise GuestImageBuildError("Rootfs symlink must remain within the image tree.")
            try:
                resolved = path.resolve(strict=True)
                resolved.relative_to(root.resolve(strict=True))
            except (OSError, ValueError) as exc:
                raise GuestImageBuildError("Rootfs symlink target is missing or escapes the image tree.") from exc
            target_bytes = target.encode("utf-8")
            total_bytes += len(target_bytes)
            if total_bytes > _MAX_ROOTFS_BYTES:
                raise GuestImageBuildError("Rootfs exceeds the total source byte budget.")
            kind = b"L"
            content_digest = hashlib.sha256(target_bytes).digest()
            size = len(target_bytes)
        elif stat.S_ISREG(info.st_mode) and info.st_nlink == 1:
            kind = b"F"
            total_bytes += info.st_size
            if total_bytes > _MAX_ROOTFS_BYTES:
                raise GuestImageBuildError("Rootfs exceeds the total source byte budget.")
            content_digest = bytes.fromhex(_sha256_file(path))
            size = info.st_size
        else:
            raise GuestImageBuildError("Rootfs contains a device, socket, FIFO, or hard-linked file.")
        if relative == "sbin/init" and kind == b"F" and mode & 0o111:
            found_init = True
        if relative == "usr/lib/jarvis/guest-vsock-agent" and kind == b"F" and mode & 0o111:
            found_agent = True
        if relative == "usr/bin/python3" and kind in (b"F", b"L") and path.is_file() and path.stat().st_mode & 0o111:
            found_python = True
        if relative == "usr/bin/node" and kind in (b"F", b"L") and path.is_file() and path.stat().st_mode & 0o111:
            found_node = True
        if relative in {
            "usr/lib/jarvis/sandbox/firecracker_host/guest_agent.py",
            "usr/lib/jarvis/sandbox/firecracker_host/vsock_transport.py",
            "usr/lib/jarvis/sandbox/firecracker_host/guest_init.py",
        } and kind == b"F":
            found_guest_modules.add(relative)
        digest.update(kind + relative.encode("utf-8") + b"\0")
        digest.update(mode.to_bytes(4, "big"))
        digest.update(size.to_bytes(8, "big"))
        digest.update(content_digest)
    required_modules = {
        "usr/lib/jarvis/sandbox/firecracker_host/guest_agent.py",
        "usr/lib/jarvis/sandbox/firecracker_host/vsock_transport.py",
        "usr/lib/jarvis/sandbox/firecracker_host/guest_init.py",
    }
    if not found_init or not found_agent or not found_python or not found_node or found_guest_modules != required_modules:
        raise GuestImageBuildError("Rootfs must contain executable init, Python 3, Node.js, the guest agent entrypoint, and its protocol modules.")
    return digest.hexdigest()


def _root_owned_immutable(path: Path) -> None:
    info = path.stat(follow_symlinks=False)
    if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o400:
        raise GuestImageBuildError("Built image artifacts must be root-owned mode 0400.")


def build_images(
    *,
    kernel: Path,
    rootfs: Path,
    output_dir: Path,
    expected_kernel_sha256: str,
    expected_rootfs_tree_sha256: str,
    image_size_mib: int,
    mke2fs: str = "/usr/sbin/mke2fs",
) -> dict[str, Any]:
    if os.geteuid() != 0:
        raise GuestImageBuildError("Image build must run in a controlled root-owned build environment.")
    for value in (expected_kernel_sha256, expected_rootfs_tree_sha256):
        if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
            raise GuestImageBuildError("Expected input hashes must be lowercase SHA-256 digests.")
    if isinstance(image_size_mib, bool) or not isinstance(image_size_mib, int) or not 256 <= image_size_mib <= 4096:
        raise GuestImageBuildError("Rootfs image size must be between 256 and 4096 MiB.")
    if (not kernel.is_absolute() or kernel.is_symlink() or not kernel.is_file()
            or kernel.resolve(strict=True) != kernel):
        raise GuestImageBuildError("Pinned guest kernel must be an existing absolute non-symlink file path.")
    if (not output_dir.is_absolute() or output_dir.is_symlink() or not output_dir.is_dir()
            or output_dir.resolve(strict=True) != output_dir):
        raise GuestImageBuildError("Output directory and its ancestors must be pre-provisioned without symlinks.")
    output_info = output_dir.stat(follow_symlinks=False)
    if output_info.st_uid != 0 or stat.S_IMODE(output_info.st_mode) & 0o077:
        raise GuestImageBuildError("Output directory must be root-owned and private (0700).")
    kernel_info = kernel.stat(follow_symlinks=False)
    if (kernel_info.st_size > _MAX_KERNEL_BYTES or kernel_info.st_uid != 0
            or stat.S_IMODE(kernel_info.st_mode) & 0o022):
        raise GuestImageBuildError("Pinned kernel must be root-owned and not group/world writable.")
    if rootfs.resolve(strict=True) != rootfs:
        raise GuestImageBuildError("Rootfs source and its ancestors must not contain symlinks.")
    kernel_digest = _sha256_file(kernel)
    tree_digest = rootfs_tree_digest(rootfs)
    for entry in [rootfs, *rootfs.rglob("*")]:
        info = entry.lstat()
        if info.st_uid != 0:
            raise GuestImageBuildError("Every immutable rootfs source entry must be root-owned.")
    if kernel_digest != expected_kernel_sha256 or tree_digest != expected_rootfs_tree_sha256:
        raise GuestImageBuildError("Kernel or rootfs tree hash does not match the pinned build inputs.")
    tool = Path(mke2fs)
    if not tool.is_absolute() or not tool.is_file() or tool.is_symlink() or tool.resolve(strict=True) != tool:
        raise GuestImageBuildError("Pinned mke2fs executable is unavailable or has a symlinked path.")
    tool_info = tool.stat(follow_symlinks=False)
    if tool_info.st_uid != 0 or stat.S_IMODE(tool_info.st_mode) & 0o022:
        raise GuestImageBuildError("mke2fs executable must be root-owned and not group/world writable.")

    kernel_out = output_dir / "vmlinux"
    rootfs_out = output_dir / "rootfs.ext4"
    manifest_out = output_dir / "guest-image-manifest.json"
    if any(path.exists() or path.is_symlink() for path in (kernel_out, rootfs_out, manifest_out)):
        raise GuestImageBuildError("Refusing to overwrite an existing guest image artifact.")
    shutil.copyfile(kernel, kernel_out, follow_symlinks=False)
    os.chown(kernel_out, 0, 0)
    os.chmod(kernel_out, 0o400)
    with rootfs_out.open("xb") as image:
        image.truncate(image_size_mib * 1024 * 1024)
    image_uuid = str(uuid.UUID(tree_digest[:32]))
    result = subprocess.run(
        [str(tool), "-F", "-t", "ext4", "-L", "JARVIS_GUEST",
         "-U", image_uuid, "-O", "^has_journal",
         "-E", "lazy_itable_init=0,lazy_journal_init=0",
         "-d", str(rootfs), str(rootfs_out)],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, timeout=180, check=False,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"},
    )
    if result.returncode != 0:
        rootfs_out.unlink(missing_ok=True)
        kernel_out.unlink(missing_ok=True)
        raise GuestImageBuildError("mke2fs failed: " + (result.stdout or "")[-1000:])
    os.chown(rootfs_out, 0, 0)
    os.chmod(rootfs_out, 0o400)
    _root_owned_immutable(kernel_out)
    _root_owned_immutable(rootfs_out)
    manifest = {
        "schema_version": 1,
        "kernel_sha256": kernel_digest,
        "rootfs_tree_sha256": tree_digest,
        "rootfs_image_sha256": _sha256_file(rootfs_out),
        "kernel_image": kernel_out.name,
        "rootfs_image": rootfs_out.name,
        "rootfs_size_bytes": rootfs_out.stat().st_size,
        "rootfs_uuid": image_uuid,
        "filesystem": "ext4",
        "journal_enabled": False,
        "build_tool": str(tool),
        "boot_args": "console=ttyS0 reboot=k panic=1 pci=off",
        "guest_agent_path": "/usr/lib/jarvis/guest-vsock-agent",
        "execution_enabled": False,
    }
    with manifest_out.open("x", encoding="utf-8") as handle:
        json.dump(manifest, handle, sort_keys=True, separators=(",", ":"))
        handle.write("\n")
    os.chown(manifest_out, 0, 0)
    os.chmod(manifest_out, 0o400)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", type=Path, required=True)
    parser.add_argument("--rootfs", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--expected-kernel-sha256", required=True)
    parser.add_argument("--expected-rootfs-tree-sha256", required=True)
    parser.add_argument("--image-size-mib", type=int, default=512)
    parser.add_argument("--mke2fs", default="/usr/sbin/mke2fs")
    args = parser.parse_args()
    manifest = build_images(
        kernel=args.kernel, rootfs=args.rootfs, output_dir=args.output_dir,
        expected_kernel_sha256=args.expected_kernel_sha256,
        expected_rootfs_tree_sha256=args.expected_rootfs_tree_sha256,
        image_size_mib=args.image_size_mib, mke2fs=args.mke2fs,
    )
    print(json.dumps(manifest, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
