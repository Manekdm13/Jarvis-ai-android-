"""Minimal guest-side allowlisted command runner for the immutable Firecracker image.

This module is installed inside the guest rootfs and is reachable only over
AF_VSOCK. It never accepts shell text, executable paths, environment variables,
or working directories from the host request.
"""
from __future__ import annotations

import argparse
import ctypes
import hashlib
import os
import resource
import selectors
import signal
import socket
import ssl
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable

from .vsock_transport import VsockGuestServer


class GuestAgentError(RuntimeError):
    pass


_WORKSPACE = Path("/workspace")
_MAX_OUTPUT = 64 * 1024
_DEFAULT_PORT = 4050


def _command_for_profile(profile: str) -> list[str]:
    if profile == "python-tests":
        return [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"]
    raise GuestAgentError("Command profile is not in the guest allowlist.")


def _child_limits(timeout_seconds: int) -> None:
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 * 1024, 64 * 1024 * 1024))
    resource.setrlimit(resource.RLIMIT_CPU, (timeout_seconds + 1, timeout_seconds + 1))
    if hasattr(resource, "RLIMIT_NPROC"):
        resource.setrlimit(resource.RLIMIT_NPROC, (128, 128))


def _kill_group(process: subprocess.Popen) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass


def _execute_bounded(
    argv: list[str],
    *,
    timeout_seconds: int,
    workspace: Path = _WORKSPACE,
    popen: Callable[..., subprocess.Popen] = subprocess.Popen,
    monotonic: Callable[[], float] = time.monotonic,
) -> tuple[int, bytes]:
    if not 1 <= timeout_seconds <= 3600 or workspace != _WORKSPACE:
        raise GuestAgentError("Guest execution bounds or workspace identity are invalid.")
    if not workspace.is_dir() or workspace.is_symlink():
        return 125, b"Approved workspace is unavailable."
    env = {
        "PATH": "/usr/bin:/bin",
        "HOME": "/nonexistent",
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "PYTHONNOUSERSITE": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    process = popen(
        argv,
        cwd=str(workspace),
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        close_fds=True,
        start_new_session=True,
        preexec_fn=lambda: _child_limits(timeout_seconds),
    )
    assert process.stdout is not None
    selector = selectors.DefaultSelector()
    output = bytearray()
    timed_out = False
    overflow = False
    deadline = monotonic() + timeout_seconds
    try:
        os.set_blocking(process.stdout.fileno(), False)
        selector.register(process.stdout, selectors.EVENT_READ)
        while selector.get_map():
            remaining = deadline - monotonic()
            if remaining <= 0:
                timed_out = True
                _kill_group(process)
                break
            events = selector.select(min(0.2, remaining))
            for key, _ in events:
                try:
                    chunk = os.read(key.fd, 8192)
                except BlockingIOError:
                    continue
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                available = _MAX_OUTPUT - len(output)
                output.extend(chunk[:max(0, available)])
                if len(chunk) > available:
                    overflow = True
                    _kill_group(process)
                    break
            if overflow:
                break
            if process.poll() is not None and not selector.get_map():
                break
        if timed_out or overflow:
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                _kill_group(process)
                process.wait()
            if timed_out:
                return 124, bytes(output)
            return 125, bytes(output)
        return process.wait(), bytes(output)
    finally:
        selector.close()
        process.stdout.close()
        if process.poll() is None:
            _kill_group(process)
            process.wait()


def run_profile(request: dict[str, Any]) -> tuple[int, bytes]:
    profile = request.get("command_profile")
    timeout = request.get("timeout_seconds")
    if isinstance(timeout, bool) or not isinstance(timeout, int):
        return 126, b"Invalid command timeout."
    try:
        argv = _command_for_profile(profile)
    except GuestAgentError as exc:
        return 126, str(exc).encode("utf-8")[:_MAX_OUTPUT]
    try:
        return _execute_bounded(argv, timeout_seconds=timeout)
    except (OSError, GuestAgentError, subprocess.SubprocessError) as exc:
        return 125, (type(exc).__name__ + ": guest command failed").encode("utf-8")


def _trusted_file(path: Path, *, private: bool = False) -> None:
    if not path.is_absolute() or path.is_symlink() or not path.is_file():
        raise GuestAgentError("Guest TLS credential path is not a regular absolute file.")
    info = path.stat(follow_symlinks=False)
    if info.st_uid != os.geteuid() or (private and (info.st_mode & 0o077)):
        raise GuestAgentError("Guest TLS credential ownership or permissions are unsafe.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=_DEFAULT_PORT)
    parser.add_argument("--credentials", type=Path, default=Path("/run/jarvis/credentials"))
    parser.add_argument("--guest-uid", type=int, default=10001)
    parser.add_argument("--guest-gid", type=int, default=10001)
    args = parser.parse_args()
    if isinstance(args.port, bool) or not 1 <= args.port <= 0xFFFFFFFF:
        raise GuestAgentError("Guest vsock port is invalid.")
    credentials = args.credentials
    cert = credentials / "guest.crt"
    key = credentials / "guest.key"
    host_ca = credentials / "host-ca.crt"
    host_cert = credentials / "host-client.crt"
    for path in (cert, key, host_ca, host_cert):
        _trusted_file(path, private=path == key)
    cert_der = ssl.PEM_cert_to_DER_cert(host_cert.read_text(encoding="ascii"))
    host_fingerprint = hashlib.sha256(cert_der).hexdigest()
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(certfile=str(cert), keyfile=str(key))
    context.load_verify_locations(cafile=str(host_ca))
    context.verify_mode = ssl.CERT_REQUIRED
    if (isinstance(args.guest_uid, bool) or not isinstance(args.guest_uid, int) or args.guest_uid <= 0
            or isinstance(args.guest_gid, bool) or not isinstance(args.guest_gid, int) or args.guest_gid <= 0):
        raise GuestAgentError("Guest service UID/GID must be unprivileged positive integers.")
    if os.geteuid() == 0:
        os.setgroups([])
        os.setgid(args.guest_gid)
        os.setuid(args.guest_uid)
    elif os.geteuid() != args.guest_uid or os.getegid() != args.guest_gid:
        raise GuestAgentError("Guest agent must run as its dedicated unprivileged UID/GID.")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.prctl(38, 1, 0, 0, 0) != 0:  # PR_SET_NO_NEW_PRIVS
        raise GuestAgentError("Could not enable no_new_privs in the guest agent.")
    os.umask(0o077)
    server = VsockGuestServer(
        tls_context=context,
        expected_host_cert_sha256=host_fingerprint,
        handler=run_profile,
        port=args.port,
    )
    server.serve_once()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
