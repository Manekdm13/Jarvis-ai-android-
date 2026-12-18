#!/usr/bin/env python3
"""Boot the built JARVIS guest and run three-engine plus specialist acceptance over mTLS vsock.

This is an ephemeral GitHub-hosted KVM smoke test. It exercises the guest mTLS
agent with disposable test certificates, but does not qualify production
credential issuance, the host, jailer/cgroup/network policy, or observer.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import binascii
import json
import os
import signal
import shutil
import ssl
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sandbox.firecracker_host.firecracker_api import FirecrackerAPI
from sandbox.firecracker_host.guest_disks import GuestDiskBuilder
from sandbox.firecracker_host.guest_credentials import GuestCredentialDiskBuilder
from sandbox.firecracker_host.vsock_transport import VsockGuestTransport, VsockTransportError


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
               output_drive: Path, credentials_drive: Path, vsock_path: Path,
               attempt_id: str, workspace_digest: str) -> None:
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
    api.request("PUT", "/drives/credentials", {
        "drive_id": "credentials", "path_on_host": str(credentials_drive),
        "is_root_device": False, "is_read_only": True,
    })
    api.request("PUT", "/vsock", {"guest_cid": 3, "uds_path": str(vsock_path)})
    api.request("PUT", "/actions", {"action_type": "InstanceStart"})


def _workspace_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _exchange_guest_request(
    request: dict[str, object],
    *,
    vsock_uds_path: str,
    tls_context: ssl.SSLContext,
    guest_cert_sha256: str,
    transport_factory=VsockGuestTransport,
) -> dict[str, object]:
    """Run the mTLS guest-agent request through Firecracker's UDS proxy."""
    if not isinstance(vsock_uds_path, str) or not vsock_uds_path.startswith("/") or len(vsock_uds_path) > 100:
        raise RuntimeError("Firecracker vsock proxy path must be absolute and bounded.")
    transport = transport_factory(
        tls_context=tls_context,
        expected_guest_cert_sha256=guest_cert_sha256,
        guest_server_name="jarvis-firecracker-guest",
        timeout_seconds=20,
    )
    return transport.run(vsock_uds_path=vsock_uds_path, guest_port=4050, request=request)


def _create_test_pki(directory: Path) -> dict[str, Path]:
    """Create disposable CI-only CA, guest server, and host client certificates."""
    directory.mkdir(mode=0o700)
    ca_key, ca_cert = directory / "ca.key", directory / "ca.crt"
    _run([
        "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
        "-keyout", str(ca_key), "-out", str(ca_cert), "-subj", "/CN=JARVIS-CI-CA",
        "-days", "1", "-addext", "basicConstraints=critical,CA:TRUE",
        "-addext", "keyUsage=critical,keyCertSign,cRLSign",
    ])
    result: dict[str, Path] = {"ca_cert": ca_cert}
    for role, eku, subject, san in (
        ("guest", "serverAuth", "/CN=jarvis-firecracker-guest", "DNS:jarvis-firecracker-guest"),
        ("host", "clientAuth", "/CN=jarvis-firecracker-host", ""),
    ):
        key, csr, cert, ext = (
            directory / f"{role}.key", directory / f"{role}.csr",
            directory / f"{role}.crt", directory / f"{role}.ext",
        )
        _run([
            "openssl", "req", "-new", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(csr), "-subj", subject,
        ])
        extension_lines = [f"extendedKeyUsage={eku}", "keyUsage=critical,digitalSignature,keyEncipherment"]
        if san:
            extension_lines.append("subjectAltName=" + san)
        ext.write_text("\n".join(extension_lines) + "\n", encoding="ascii")
        _run([
            "openssl", "x509", "-req", "-in", str(csr), "-CA", str(ca_cert),
            "-CAkey", str(ca_key), "-CAcreateserial", "-out", str(cert),
            "-days", "1", "-extfile", str(ext),
        ])
        result[f"{role}_key"] = key
        result[f"{role}_cert"] = cert
    for key in (ca_key, result["guest_key"], result["host_key"]):
        key.chmod(0o600)
    return result

def _validate_response(response: dict[str, object]) -> bytes:
    required = {"schema_version", "attempt_id", "exit_code", "output_bytes",
                "output_sha256", "output_b64"}
    if not isinstance(response, dict) or set(response) != required:
        raise RuntimeError("Guest returned a non-canonical response.")
    if response["schema_version"] != 1 or response["attempt_id"] != "ci-fc-smoke":
        raise RuntimeError("Guest response identity mismatch.")
    encoded = response["output_b64"]
    if not isinstance(encoded, str):
        raise RuntimeError("Guest output encoding is invalid.")
    try:
        output = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise RuntimeError("Guest output is not valid base64.") from exc
    if response["output_bytes"] != len(output) or response["output_sha256"] != hashlib.sha256(output).hexdigest():
        raise RuntimeError("Guest output length or SHA-256 digest mismatch.")
    if response["exit_code"] != 0:
        # Preserve the actual command failure in CI logs. Previously the smoke
        # surfaced only the numeric status, hiding Node's test-runner diagnostics.
        detail = output.decode("utf-8", errors="replace")[-8000:].strip()
        suffix = f"; guest output: {detail}" if detail else "; guest output was empty"
        raise RuntimeError("Guest test profile failed: " + str(response["exit_code"]) + suffix)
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
            "import subprocess\n"
            "import unittest\n"
            "from pathlib import Path\n"
            "class GuestBootSmoke(unittest.TestCase):\n"
            "    def test_workspace_and_output_mounts_are_available(self):\n"
            "        self.assertTrue(Path('/workspace/tests/test_guest_smoke.py').is_file())\n"
            "        self.assertTrue(Path('/output').is_dir())\n"
            "        self.assertTrue(Path('/run/jarvis/credentials').is_dir())\n"
            "    def test_worker_specialist_acceptance_runs_inside_the_guest(self):\n"
            "        result = subprocess.run([\"/usr/bin/node\", \"--jitless\", \"--test\", "
            "\"worker/test/specialist_execution.integration.test.mjs\"], "
            "cwd=\"/workspace\", stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, "
            "stderr=subprocess.STDOUT, timeout=45, check=False, "
            "env={\"PATH\": \"/usr/bin:/bin\", \"LANG\": \"C.UTF-8\", "
            "\"LC_ALL\": \"C.UTF-8\", \"HOME\": \"/nonexistent\"})\n"
            "        self.assertEqual(0, result.returncode, result.stdout.decode('utf-8', 'replace'))\n",
            encoding="utf-8",
        )
        # Include only the real three-engine orchestration modules and their
        # focused acceptance suite; no other repository source or secrets enter
        # the disposable guest workspace.
        (workspace / "scripts").mkdir(mode=0o700)
        shutil.copy2(ROOT / "scripts/jarvis_capability_growth.py",
                     workspace / "scripts/jarvis_capability_growth.py")
        shutil.copy2(ROOT / "scripts/jarvis_three_engine_orchestrator.py",
                     workspace / "scripts/jarvis_three_engine_orchestrator.py")
        shutil.copy2(ROOT / "tests/test_three_engine_orchestrator.py",
                     tests / "test_three_engine_orchestrator.py")
        # Stage the real dependency-free Worker specialist suite; omit packages and secrets.
        shutil.copytree(ROOT / "worker", workspace / "worker",
                        ignore=shutil.ignore_patterns("node_modules", "dist", ".wrangler"))
        # Node's built-in TypeScript stripper requires WebAssembly. The guest
        # intentionally denies executable-memory transitions, so transpile and
        # bundle on the disposable host before the workspace is sealed read-only.
        # Only the resulting self-contained JavaScript test enters the guest.
        guest_test = workspace / "worker/test/specialist_execution.integration.test.mjs"
        _run([
            "npx", "--yes", "esbuild@0.25.11",
            str(ROOT / "worker/test/specialist_execution.integration.test.mjs"),
            "--bundle", "--platform=node", "--format=esm", "--target=node24",
            "--external:node:*", "--outfile=" + str(guest_test),
        ])
        _run(["node", "--check", str(guest_test)])
        _run(["node", "--test", str(guest_test)])
        disk_dir = root / "disks"
        disk_dir.mkdir(mode=0o700)
        disks = GuestDiskBuilder(expected_owner_uid=0).build(
            staged_workspace=str(workspace), attempt_directory=str(disk_dir)
        )
        pki = _create_test_pki(root / "pki")
        credentials_drive = Path(GuestCredentialDiskBuilder(
            credential_provider=lambda _request: {
                "guest.crt": pki["guest_cert"].read_bytes(),
                "guest.key": pki["guest_key"].read_bytes(),
                "host-ca.crt": pki["ca_cert"].read_bytes(),
                "host-client.crt": pki["host_cert"].read_bytes(),
            },
            expected_owner_uid=0,
        ).build(request={"attempt_id": "ci-fc-smoke"}, attempt_directory=str(disk_dir)))
        work_drive = Path(disks.workspace_image)
        output_drive = Path(disks.output_image)
        guest_der = ssl.PEM_cert_to_DER_cert(pki["guest_cert"].read_text(encoding="ascii"))
        guest_cert_sha256 = hashlib.sha256(guest_der).hexdigest()
        tls_context = ssl.create_default_context(ssl.Purpose.SERVER_AUTH, cafile=str(pki["ca_cert"]))
        tls_context.load_cert_chain(certfile=str(pki["host_cert"]), keyfile=str(pki["host_key"]))
        tls_context.minimum_version = ssl.TLSVersion.TLSv1_2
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
                    output_drive=output_drive, credentials_drive=credentials_drive,
                    vsock_path=vsock_path, attempt_id=attempt_id, workspace_digest=digest,
                )
                request = {
                    "schema_version": 1,
                    "attempt_id": attempt_id,
                    "workspace_digest": digest,
                    "command_profile": "python-tests",
                    "timeout_seconds": 30,
                }
                deadline = time.monotonic() + 120
                last_error: VsockTransportError | None = None
                while time.monotonic() < deadline:
                    if process.poll() is not None:
                        raise RuntimeError("Firecracker exited while the guest was booting.")
                    try:
                        response = _exchange_guest_request(
                            request, vsock_uds_path=str(vsock_path),
                            tls_context=tls_context, guest_cert_sha256=guest_cert_sha256,
                        )
                        output = _validate_response(response)
                    except VsockTransportError as exc:
                        last_error = exc
                        time.sleep(2)
                        continue
                    print(output.decode("utf-8", errors="replace"))
                    print("FIRECRACKER_KVM_VSOCK_SMOKE_OK three_engine=python-tests worker_specialists=node24-jitless")
                    return
                raise RuntimeError(f"Guest did not complete the approved python-tests profile before timeout: {last_error}")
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
