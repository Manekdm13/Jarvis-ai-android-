#!/usr/bin/env python3
"""Boot the built JARVIS guest in Firecracker and run one bounded test over vsock.

This is an ephemeral GitHub-hosted KVM smoke test. It does not qualify the
production host, jailer/cgroup/network policy, mTLS credential provisioning,
or the independent teardown observer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import binascii
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sandbox.firecracker_host.firecracker_api import FirecrackerAPI
from sandbox.firecracker_host.guest_disks import GuestDiskBuilder


def _run(argv: list[str], *, cwd: Path | None = None) -> None:
    subprocess.run(argv, cwd=cwd, stdin=subprocess.DEVNULL, check=True,
                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)


def _verify_guest_artifacts(image_dir: Path) -> None:
    if not image_dir.is_absolute() or image_dir.is_symlink() or not image_dir.is_dir():
        raise RuntimeError("Guest image directory must be an absolute real directory.")
    _run(["sha256sum", "--check", "SHA256SUMS"], cwd=image_dir)
    for name in ("vmlinux", "initrd.img", "rootfs.ext4"):
        path = image_dir / name
        if path.is_symlink() or not path.is_file() or path.stat().st_size <= 0:
            raise RuntimeError(f"Guest image artifact is missing or invalid: {name}")


def _configure(api: FirecrackerAPI, *, image_dir: Path, work_drive: Path,
               output_drive: Path, vsock_path: Path, attempt_id: str,
               workspace_digest: str) -> None:
    api.request("PUT", "/machine-config", {
        "vcpu_count": 2, "mem_size_mib": 1024, "smt": False,
        "track_dirty_pages": False,
    })
    api.request("PUT", "/boot-source", {
        "kernel_image_path": str(image_dir / "vmlinux"),
        "initrd_path": str(image_dir / "initrd.img"),
        "boot_args": (
            "console=ttyS0 reboot=k panic=1 pci=off root=/dev/vda "
            "rootfstype=ext4 rootwait ro systemd.show_status=true "
            "systemd.log_target=console "
            f"jarvis.attempt_id={attempt_id} "
            f"jarvis.workspace_digest={workspace_digest}"
        ),
    })
    api.request("PUT", "/drives/rootfs", {
        "drive_id": "rootfs", "path_on_host": str(image_dir / "rootfs.ext4"),
        "is_root_device": True, "is_read_only": True,
    })
    api.request("PUT", "/drives/workspace", {
        "drive_id": "workspace", "path_on_host": str(work_drive),
        "is_root_device": False, "is_read_only": True,
    })
    api.request("PUT", "/drives/output", {
        "drive_id": "output", "path_on_host": str(output_drive),
        "is_root_device": False, "is_read_only": False,
    })
    api.request("PUT", "/vsock", {"guest_cid": 3, "uds_path": str(vsock_path)})
    api.request("PUT", "/actions", {"action_type": "InstanceStart"})


def _workspace_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _exchange_guest_request(request: dict[str, object], *, vsock_uds_path: str,
                            socket_factory=socket.socket) -> dict[str, object]:
    """Exercise the immutable image's bounded legacy guest-init endpoint.

    Firecracker exposes guest AF_VSOCK through a host Unix-domain proxy socket;
    the host must issue CONNECT <port>\n and receive OK <host-port>\n first.
    This disposable smoke does not qualify production mTLS credential delivery.
    """
    raw = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if not 1 <= len(raw) <= 64 * 1024:
        raise RuntimeError("Guest smoke request exceeds the protocol byte budget.")
    if not isinstance(vsock_uds_path, str) or not vsock_uds_path.startswith("/") or len(vsock_uds_path) > 100:
        raise RuntimeError("Firecracker vsock proxy path must be absolute and bounded.")
    with socket_factory(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
        conn.settimeout(20)
        conn.connect(vsock_uds_path)
        conn.sendall(b"CONNECT 1052\\n")
        handshake = bytearray()
        while not handshake.endswith(b"\\n") and len(handshake) <= 128:
            part = conn.recv(1)
            if not part:
                break
            handshake.extend(part)
        import re
        if re.fullmatch(rb"OK ([0-9]+)\\n", bytes(handshake)) is None:
            raise RuntimeError("Firecracker returned an invalid vsock proxy handshake.")
        host_port = int(handshake.split(b" ")[1])
        if not (1 << 30) <= host_port < (1 << 31):
            raise RuntimeError("Firecracker returned an invalid host-side vsock port.")
        conn.sendall(struct.pack("!I", len(raw)) + raw)
        header = bytearray()
        while len(header) < 4:
            part = conn.recv(4 - len(header))
            if not part:
                raise RuntimeError("Guest closed the vsock channel before its response header.")
            header.extend(part)
        size = struct.unpack("!I", header)[0]
        if not 1 <= size <= 64 * 1024:
            raise RuntimeError("Guest response frame exceeds the protocol byte budget.")
        payload = bytearray()
        while len(payload) < size:
            part = conn.recv(size - len(payload))
            if not part:
                raise RuntimeError("Guest closed the vsock channel before its response completed.")
            payload.extend(part)
    response = json.loads(payload.decode("utf-8"))
    if not isinstance(response, dict):
        raise RuntimeError("Guest response is not a JSON object.")
    return response

def _validate_response(response: dict[str, object]) -> bytes:
    required = {"schema_version", "attempt_id", "exit_code", "output_bytes",
                "output_sha256", "output_b64"}
    if not isinstance(response, dict) or set(response) != required:
        raise RuntimeError("Guest returned a non-canonical response.")
    if response["schema_version"] != 1 or response["attempt_id"] != "ci-fc-smoke":
        raise RuntimeError("Guest response identity mismatch.")
    if response["exit_code"] != 0:
        raise RuntimeError("Guest test profile failed: " + str(response["exit_code"]))
    encoded = response["output_b64"]
    if not isinstance(encoded, str):
        raise RuntimeError("Guest output encoding is invalid.")
    try:
        output = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RuntimeError("Guest output is not valid base64.") from exc
    if response["output_bytes"] != len(output) or response["output_sha256"] != hashlib.sha256(output).hexdigest():
        raise RuntimeError("Guest output length or SHA-256 digest mismatch.")
    return output


def run_smoke(firecracker_bin: Path, image_dir: Path) -> None:
    if os.geteuid() != 0:
        raise RuntimeError("The disposable KVM smoke test must run with root access.")
    kvm = os.open("/dev/kvm", os.O_RDWR | os.O_CLOEXEC)
    os.close(kvm)
    _verify_guest_artifacts(image_dir)

    with tempfile.TemporaryDirectory(prefix="jarvis-fc-smoke-", dir="/tmp") as temp:
        root = Path(temp)
        os.chmod(root, 0o700)
        workspace = root / "workspace"
        tests = workspace / "tests"
        tests.mkdir(parents=True, mode=0o700)
        (tests / "test_guest_smoke.py").write_text(
            "import unittest\n"
            "class GuestBootSmoke(unittest.TestCase):\n"
            "    def test_workspace_is_visible_inside_microvm(self):\n"
            "        from pathlib import Path\n"
            "        self.assertTrue(Path('/workspace/tests/test_guest_smoke.py').is_file())\n"
            "        self.assertTrue(Path('/output').is_dir())\n",
            encoding="utf-8",
        )
        disk_dir = root / "disks"
        disk_dir.mkdir(mode=0o700)
        disks = GuestDiskBuilder(expected_owner_uid=0).build(
            staged_workspace=str(workspace), attempt_directory=str(disk_dir)
        )
        work_drive = Path(disks.workspace_image)
        output_drive = Path(disks.output_image)
        digest = _workspace_digest(work_drive)
        attempt_id = "ci-fc-smoke"
        api_socket = root / "api.sock"
        vsock_path = root / "vsock.sock"
        serial_log = root / "guest-serial.log"
        firecracker_log = root / "firecracker.log"

        with serial_log.open("wb") as serial, firecracker_log.open("wb") as errors:
            process = subprocess.Popen(
                [str(firecracker_bin), "--api-sock", str(api_socket)],
                stdin=subprocess.DEVNULL, stdout=serial, stderr=errors,
                close_fds=True, start_new_session=True,
                env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C", "LC_ALL": "C"},
            )
            try:
                deadline = time.monotonic() + 20
                while not api_socket.exists():
                    if process.poll() is not None:
                        raise RuntimeError("Firecracker exited before creating its API socket.")
                    if time.monotonic() >= deadline:
                        raise RuntimeError("Firecracker API socket did not become ready.")
                    time.sleep(0.1)
                api = FirecrackerAPI(str(api_socket), timeout_seconds=5)
                _configure(
                    api, image_dir=image_dir, work_drive=work_drive,
                    output_drive=output_drive, vsock_path=vsock_path,
                    attempt_id=attempt_id, workspace_digest=digest,
                )
                request = {
                    "schema_version": 1,
                    "attempt_id": attempt_id,
                    "workspace_digest": digest,
                    "command_profile": "python-tests",
                    "timeout_seconds": 30,
                }
                deadline = time.monotonic() + 120
                last_error: Exception | None = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("Firecracker exited while the guest was booting.")
                    try:
                        response = _exchange_guest_request(request, vsock_uds_path=str(vsock_path))
                    except Exception as exc:
                        last_error = exc
                        time.sleep(2)
                        continue
                    output = _validate_response(response)
                    print(output.decode("utf-8", errors="replace"))
                    print("FIRECRACKER_KVM_VSOCK_SMOKE_OK")
                    return
                raise RuntimeError(f"Guest did not complete its vsock test before timeout: {last_error}")
            except Exception:
                errors.flush()
                tail = firecracker_log.read_text(encoding="utf-8", errors="replace")[-12000:]
                if tail:
                    print(tail, file=sys.stderr)
                serial.flush()
                serial_tail = serial_log.read_text(encoding="utf-8", errors="replace")[-12000:]
                if serial_tail:
                    print(serial_tail, file=sys.stderr)
                raise
            finally:
                if process.poll() is None:
                    process.send_signal(signal.SIGTERM)
                    try:
                        process.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--firecracker-bin", type=Path, required=True)
    parser.add_argument("--image-dir", type=Path, required=True)
    args = parser.parse_args()
    try:
        run_smoke(args.firecracker_bin.resolve(strict=True), args.image_dir.resolve(strict=True))
    except Exception as exc:
        print(f"Firecracker KVM/vsock smoke failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
