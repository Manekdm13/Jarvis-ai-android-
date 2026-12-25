"""Concrete supervisor adapter for a provisioned Firecracker Linux host.

All authority-bearing operations are injected from separately provisioned host
services: attempt fencing, guest transport, observer signature verification,
receipt signing/verification, and quarantine storage. Missing dependencies are
fatal; this module has no subprocess, Termux, container, or local-execution
fallback.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import shutil
import stat
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Callable

from .cid_registry import CidRegistryError
from .firecracker_api import FirecrackerAPI
from .guest_disks import GuestDiskBuilder, GuestDiskError
from .guest_credentials import GuestCredentialDiskBuilder, GuestCredentialError
from .jailer import JailedVM, JailerConfig, JailerProcess
from .linux_resources import Boundary, LinuxResourceManager
from .staging import stage_workspace
from .supervisor import AttemptRequest, TeardownEvidence


class HostBackendError(RuntimeError):
    """The provisioned host adapter could not safely complete an operation."""


@dataclass
class _Runtime:
    staged_path: str | None = None
    boundary: Boundary | None = None
    jailer: JailerProcess | None = None
    vm: JailedVM | None = None
    config: JailerConfig | None = None
    observer_attestation: dict[str, Any] | None = None
    guest_disks_dir: str | None = None
    guest_credentials_image: str | None = None
    guest_cid: int | None = None


def _require_volatile_staging_root(value: str) -> Path:
    """Require all staged workspaces and guest credential images to live on /run tmpfs."""
    root = Path(value)
    runtime_root = Path("/run/jarvis-host")
    if not root.is_absolute() or root.is_symlink():
        raise HostBackendError("Staging root must be an absolute non-symlink path.")
    try:
        relative = root.relative_to(runtime_root)
    except ValueError as exc:
        raise HostBackendError(
            "Staging root must be beneath the systemd-managed volatile /run/jarvis-host directory."
        ) from exc
    if not relative.parts or any(part in {"", ".", ".."} for part in relative.parts):
        raise HostBackendError("Staging root must be a dedicated child of the volatile runtime directory.")
    return root


def validate_guest_response(result: dict[str, Any], expected_attempt_id: str) -> dict[str, Any]:
    """Validate the bounded guest-init response before it reaches output quarantine."""
    required = {"schema_version", "attempt_id", "exit_code", "output_bytes", "output_sha256", "output_b64"}
    if not isinstance(result, dict) or set(result) != required:
        raise HostBackendError("Guest transport returned a non-canonical response.")
    if isinstance(result["schema_version"], bool) or result["schema_version"] != 1 or result["attempt_id"] != expected_attempt_id:
        raise HostBackendError("Guest response schema or attempt identity mismatch.")
    exit_code = result["exit_code"]
    output_bytes = result["output_bytes"]
    if isinstance(exit_code, bool) or not isinstance(exit_code, int) or not 0 <= exit_code <= 255:
        raise HostBackendError("Guest response exit code is invalid.")
    if isinstance(output_bytes, bool) or not isinstance(output_bytes, int) or not 0 <= output_bytes <= 64 * 1024:
        raise HostBackendError("Guest response exceeds the hard output budget.")
    encoded = result["output_b64"]
    digest = result["output_sha256"]
    if not isinstance(encoded, str) or len(encoded) > 4 * ((64 * 1024 + 2) // 3):
        raise HostBackendError("Guest response output encoding exceeds its byte budget.")
    if not isinstance(digest, str) or len(digest) != 64:
        raise HostBackendError("Guest response digest is malformed.")
    try:
        payload = base64.b64decode(encoded, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise HostBackendError("Guest response output is not valid base64.") from exc
    if len(payload) != output_bytes or hashlib.sha256(payload).hexdigest() != digest:
        raise HostBackendError("Guest response output length or digest mismatch.")
    return result


class FirecrackerHostBackend:
    """Wire real staging, cgroup/netns, jailer, API, guest and proof services."""

    def __init__(
        self,
        *,
        staging_root: str,
        resource_manager: LinuxResourceManager,
        io_read_bps: int = 100_000_000,
        io_write_bps: int = 100_000_000,
        jailer_config_factory: Callable[[AttemptRequest, Boundary, str], JailerConfig],
        allowed_paths: Callable[[AttemptRequest], list[str]],
        claim_attempt_once: Callable[[AttemptRequest], None],
        guest_runner: Callable[[AttemptRequest, JailedVM], dict[str, Any]],
        guest_credential_disk_builder: GuestCredentialDiskBuilder,
        credential_releaser: Callable[[AttemptRequest], None],
        guest_disk_builder: GuestDiskBuilder | None = None,
        output_quarantiner: Callable[[AttemptRequest, dict[str, Any]], dict[str, Any]],
        teardown_observer: Callable[[AttemptRequest, dict[str, str]], tuple[TeardownEvidence, dict[str, Any]]],
        verify_observer_attestation: Callable[[TeardownEvidence, dict[str, Any]], bool],
        receipt_signer: Callable[[AttemptRequest, dict[str, Any], TeardownEvidence, dict[str, Any]], dict[str, Any]],
        receipt_verifier: Callable[[AttemptRequest, dict[str, Any]], bool],
        quarantine: Callable[[AttemptRequest, str], None],
        guest_cid_registry: Any,
    ):
        if os.geteuid() != 0:
            raise HostBackendError("Firecracker host backend must run as its dedicated root service.")
        root = _require_volatile_staging_root(staging_root)
        if not root.is_dir():
            raise HostBackendError("Volatile staging root must be an existing directory under /run/jarvis-host.")
        info = root.stat(follow_symlinks=False)
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != 0 or stat.S_IMODE(info.st_mode) & 0o077:
            raise HostBackendError("Staging root must be root-owned and mode 0700 or stricter.")
        if not callable(guest_runner):
            raise HostBackendError("An explicitly configured mutually authenticated guest transport is mandatory.")
        if not callable(getattr(guest_credential_disk_builder, "build", None)):
            raise HostBackendError("A trusted per-attempt guest TLS credential disk builder is mandatory.")
        if not callable(credential_releaser):
            raise HostBackendError("A per-attempt guest credential revoker is mandatory.")
        credential_authority = getattr(
            getattr(guest_credential_disk_builder, "credential_provider", None),
            "__self__", None,
        )
        if (credential_authority is None
                or getattr(guest_runner, "__self__", None) is not credential_authority
                or getattr(credential_releaser, "__self__", None) is not credential_authority):
            raise HostBackendError(
                "Guest disk issuance, mTLS execution, and revocation must share one per-attempt TLS authority."
            )
        if not callable(getattr(credential_authority, "recover_pending_revocations", None)):
            raise HostBackendError(
                "A restart-recoverable guest certificate revocation authority is mandatory."
            )
        dependencies = (
            resource_manager, jailer_config_factory, allowed_paths, claim_attempt_once,
            guest_runner, credential_releaser, output_quarantiner, teardown_observer,
            verify_observer_attestation, receipt_signer, receipt_verifier, quarantine,
        )
        if any(dep is None or not callable(dep) and dep is not resource_manager for dep in dependencies):
            raise HostBackendError("Every privileged host dependency must be explicitly configured.")
        if (not callable(getattr(guest_cid_registry, "reserve", None))
                or not callable(getattr(guest_cid_registry, "release_after_verified_teardown", None))):
            raise HostBackendError("A durable guest-CID registry is mandatory; in-memory CID allocation is forbidden.")
        # Reconcile durable guest certificate revocations before the host
        # backend can accept another execution. Any unavailable CA or corrupt
        # journal fails host initialization closed; pending records remain for
        # the next restart/retry.
        try:
            credential_authority.recover_pending_revocations()
        except Exception as exc:
            raise HostBackendError(
                "Pending guest certificate revocations could not be reconciled; host startup is blocked."
            ) from exc
        self.staging_root = root
        if any(isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 10 * 1024**3
               for value in (io_read_bps, io_write_bps)):
            raise HostBackendError("Host I/O enforcement rates must be positive and within hard caps.")
        self.resource_manager = resource_manager
        self.io_read_bps = io_read_bps
        self.io_write_bps = io_write_bps
        self.jailer_config_factory = jailer_config_factory
        self.allowed_paths = allowed_paths
        self.claim_attempt_once = claim_attempt_once
        self.guest_runner = guest_runner
        self.guest_credential_disk_builder = guest_credential_disk_builder
        self.credential_releaser = credential_releaser
        self.guest_disk_builder = guest_disk_builder or GuestDiskBuilder(expected_owner_uid=os.geteuid())
        self.output_quarantiner = output_quarantiner
        self.teardown_observer = teardown_observer
        self.verify_observer_attestation = verify_observer_attestation
        self.receipt_signer = receipt_signer
        self.receipt_verifier = receipt_verifier
        self.quarantine = quarantine
        self.guest_cid_registry = guest_cid_registry
        self._runtime: dict[str, _Runtime] = {}

    def _get(self, request: AttemptRequest) -> _Runtime:
        runtime = self._runtime.get(request.attempt_id)
        if runtime is None:
            raise HostBackendError("Attempt has no host runtime state.")
        return runtime

    def claim_attempt(self, request: AttemptRequest) -> None:
        if request.attempt_id in self._runtime:
            raise HostBackendError("Attempt identity reuse is forbidden.")
        # Consume the durable approval/fencing claim, then reserve a CID in a
        # cross-process persistent registry before any VM resources are created.
        self.claim_attempt_once(request)
        try:
            cid = self.guest_cid_registry.reserve(request.attempt_id)
        except Exception as exc:
            self.quarantine(request, "durable guest-CID reservation failed")
            raise HostBackendError("Durable guest-CID reservation failed; refusing to launch a VM.") from exc
        self._runtime[request.attempt_id] = _Runtime(guest_cid=cid)

    def stage_workspace(self, request: AttemptRequest) -> str:
        runtime = self._get(request)
        destination = self.staging_root / request.attempt_id
        try:
            destination.mkdir(mode=0o700)
            staged = stage_workspace(
                request.manifest, request.payloads, destination,
                expected_attempt_id=request.attempt_id,
                expected_task_id=request.task_id,
                expected_approval_scope_digest=request.approval_scope_digest,
                expected_fencing_token=request.fencing_token,
                allowed_paths=self._effective_allowed_paths(request),
                expected_owner_uid=0,
            )
        except Exception as exc:
            raise HostBackendError("Workspace validation or secure staging failed.") from exc
        if staged["workspace_digest"] != request.workspace_digest:
            raise HostBackendError("Staged workspace digest differs from the approved request.")
        runtime.staged_path = str(destination)
        return runtime.staged_path

    def _effective_allowed_paths(self, request: AttemptRequest) -> list[str]:
        approved = request.allowed_paths
        effective = self.allowed_paths(request)
        if (not isinstance(approved, list) or not approved
                or not isinstance(effective, list) or not effective):
            raise HostBackendError("A non-empty owner-approved and host-enforced path scope is required.")
        for path in effective:
            if not isinstance(path, str) or not any(
                path == owner_path or path.startswith(owner_path.rstrip("/") + "/")
                for owner_path in approved if isinstance(owner_path, str)
            ):
                raise HostBackendError("Host path scope exceeds the direct owner-approved allowlist.")
        if len(set(effective)) != len(effective):
            raise HostBackendError("Host path scope contains duplicate entries.")
        return effective

    def create_resource_boundary(self, request: AttemptRequest, staged_path: str) -> str:
        runtime = self._get(request)
        if runtime.staged_path != staged_path:
            raise HostBackendError("Staged workspace identity mismatch.")
        limits = request.limits
        expected = {"cpu_millis", "memory_bytes", "disk_bytes", "pids", "wall_clock_ms", "output_bytes"}
        if not isinstance(limits, dict) or set(limits) != expected:
            raise HostBackendError("Exact owner-approved CPU, memory, disk, PID, wall-clock and output limits are required.")
        hard_caps = {
            "cpu_millis": 16_000,
            "memory_bytes": 16 * 1024**3,
            "disk_bytes": 10 * 1024**3,
            "pids": 512,
            "wall_clock_ms": 60 * 60 * 1000,
            "output_bytes": 64 * 1024**2,
        }
        if any(
            isinstance(value, bool) or not isinstance(value, int)
            or value <= 0 or value > hard_caps[key]
            for key, value in limits.items()
        ):
            raise HostBackendError("Owner-approved resource limits exceed host hard caps.")
        enforced = {
            "cpu_millis": limits["cpu_millis"],
            "memory_bytes": limits["memory_bytes"],
            "pids": limits["pids"],
            "io_read_bps": self.io_read_bps,
            "io_write_bps": self.io_write_bps,
        }
        runtime.boundary = self.resource_manager.create(request.attempt_id, enforced)
        return request.attempt_id

    def launch_firecracker(self, request: AttemptRequest, staged_path: str, boundary_id: str) -> str:
        runtime = self._get(request)
        boundary = runtime.boundary
        if boundary is None or boundary_id != request.attempt_id or staged_path != runtime.staged_path:
            raise HostBackendError("Resource boundary or staged workspace identity mismatch.")
        config = self.jailer_config_factory(request, boundary, staged_path)
        if not isinstance(config, JailerConfig):
            raise HostBackendError("Host configuration factory returned an invalid jailer config.")
        disk_parent = self.staging_root / "guest-disks"
        try:
            disk_parent.mkdir(mode=0o700, exist_ok=True)
            parent_info = disk_parent.stat(follow_symlinks=False)
            if disk_parent.is_symlink() or not stat.S_ISDIR(parent_info.st_mode) or parent_info.st_uid != 0 or stat.S_IMODE(parent_info.st_mode) & 0o077:
                raise HostBackendError("Guest disk parent must be root-owned and private.")
            disk_dir = disk_parent / request.attempt_id
            disk_dir.mkdir(mode=0o700)
            runtime.guest_disks_dir = str(disk_dir)
            disks = self.guest_disk_builder.build(
                staged_workspace=staged_path,
                attempt_directory=str(disk_dir),
            )
            credentials_image = self.guest_credential_disk_builder.build(
                request=request,
                attempt_directory=str(disk_dir),
            )
            credentials_path = Path(credentials_image)
            if (credentials_path != disk_dir / "credentials-drive"
                    or credentials_path.is_symlink() or not credentials_path.is_file()
                    or credentials_path.stat(follow_symlinks=False).st_uid != 0
                    or stat.S_IMODE(credentials_path.stat(follow_symlinks=False).st_mode) != 0o440):
                raise HostBackendError("Guest credential image failed host ownership and mode verification.")
            runtime.guest_credentials_image = str(credentials_path)
            disk_images = (
                Path(disks.workspace_image), Path(disks.output_image), credentials_path,
            )
            total_disk_bytes = sum(path.stat(follow_symlinks=False).st_size for path in disk_images)
            if total_disk_bytes > request.limits["disk_bytes"]:
                raise HostBackendError("Provisioned guest disk images exceed the owner-approved disk budget.")
            config = replace(
                config,
                workspace_image=disks.workspace_image,
                output_image=disks.output_image,
                credentials_image=str(credentials_path),
            )
        except (OSError, GuestDiskError, GuestCredentialError, HostBackendError, TypeError, ValueError) as exc:
            if runtime.guest_disks_dir:
                shutil.rmtree(runtime.guest_disks_dir, ignore_errors=True)
                runtime.guest_disks_dir = None
            raise HostBackendError("Per-attempt guest workspace/output disk creation failed.") from exc
        jailer = JailerProcess(config)
        runtime.config = config
        runtime.jailer = jailer
        # Save process identity before API configuration so supervisor cleanup
        # can still stop a VM when an API call fails midway through boot.
        vm = jailer.launch(request.attempt_id)
        runtime.vm = vm
        if runtime.guest_cid is None:
            raise HostBackendError("A durable guest-CID reservation is required before VM start.")
        api = FirecrackerAPI(vm.api_socket)
        api.configure_and_start(
            vcpu_count=config.vcpu_count,
            memory_mib=config.memory_mib,
            kernel_path="/kernel",
            initrd_path="/initrd",
            rootfs_path="/rootfs",
            boot_args=config.boot_args,
            tap_name=boundary.tap_name,
            vsock_path="/vsock.sock",
            guest_cid=runtime.guest_cid,
            attempt_id=request.attempt_id,
            workspace_digest=request.workspace_digest,
            workspace_drive_path="/workspace-drive",
            output_drive_path="/output-drive",
            credentials_drive_path="/credentials-drive",
        )
        return request.attempt_id

    def await_guest_completion(self, request: AttemptRequest, vm_id: str) -> dict[str, Any]:
        runtime = self._get(request)
        if vm_id != request.attempt_id or runtime.vm is None:
            raise HostBackendError("Guest completion requested for an unknown VM.")
        result = self.guest_runner(request, runtime.vm)
        return validate_guest_response(result, request.attempt_id)

    def quarantine_outputs(self, request: AttemptRequest, output: dict[str, Any]) -> dict[str, Any]:
        result = self.output_quarantiner(request, output)
        if not isinstance(result, dict) or not result:
            raise HostBackendError("Output quarantine did not return a verified manifest.")
        return result

    def terminate_attempt(self, request: AttemptRequest, vm_id: str | None, boundary_id: str | None) -> None:
        runtime = self._get(request)
        if runtime.vm is not None and runtime.jailer is not None:
            runtime.jailer.stop(runtime.vm)
            if runtime.vm.process.poll() is None:
                raise HostBackendError("Firecracker process remains alive after stop request.")
        if runtime.boundary is not None:
            self.resource_manager.terminate(runtime.boundary)
        if runtime.guest_disks_dir is not None:
            shutil.rmtree(runtime.guest_disks_dir, ignore_errors=False)
            runtime.guest_disks_dir = None
        if runtime.config is not None:
            jail_dir = Path(runtime.config.chroot_base) / Path(runtime.config.firecracker_path).name / request.attempt_id
            expected_parent = Path(runtime.config.chroot_base) / Path(runtime.config.firecracker_path).name
            if jail_dir.parent != expected_parent or jail_dir.name != request.attempt_id or jail_dir.is_symlink():
                raise HostBackendError("Refusing to remove a jail path outside the pinned attempt directory.")
            if jail_dir.exists():
                shutil.rmtree(jail_dir)
        staged = self.staging_root / request.attempt_id
        if staged.exists():
            if staged.parent != self.staging_root or staged.is_symlink():
                raise HostBackendError("Refusing to remove an unexpected staging path.")
            shutil.rmtree(staged)
        try:
            self.credential_releaser(request)
        except Exception as exc:
            raise HostBackendError("Per-attempt guest certificate revocation failed.") from exc

    def independently_observe_teardown(self, request: AttemptRequest) -> TeardownEvidence:
        runtime = self._get(request)
        boundary = runtime.boundary
        config = runtime.config
        if boundary is None or config is None:
            raise HostBackendError("Cannot request teardown attestation without complete resource identities.")
        paths = {
            "cgroup_path": boundary.cgroup_path,
            "netns_name": boundary.netns_name,
            "tap_name": boundary.tap_name,
            "jail_root": str(Path(config.chroot_base) / Path(config.firecracker_path).name / request.attempt_id / "root"),
        }
        evidence, attestation = self.teardown_observer(request, paths)
        if not isinstance(evidence, TeardownEvidence) or not isinstance(attestation, dict):
            raise HostBackendError("Independent observer returned malformed evidence.")
        if self.verify_observer_attestation(evidence, attestation) is not True:
            raise HostBackendError("Independent observer signature failed pinned-key verification.")
        if not evidence.complete(request.attempt_id) or evidence.observer_id in ("", "host-observer-unqualified"):
            raise HostBackendError("Independent teardown evidence is incomplete or not qualified.")
        # A CID is reusable only after pinned-key verification of complete,
        # independent teardown evidence. Any failure retains the reservation.
        if runtime.guest_cid is None:
            raise HostBackendError("Cannot release a guest CID without its durable reservation identity.")
        try:
            self.guest_cid_registry.release_after_verified_teardown(request.attempt_id, runtime.guest_cid)
        except Exception as exc:
            raise HostBackendError("Verified teardown succeeded but durable CID release failed; reservation retained.") from exc
        runtime.observer_attestation = attestation
        return evidence

    def sign_execution_receipt(self, request: AttemptRequest, output: dict[str, Any], evidence: TeardownEvidence) -> dict[str, Any]:
        runtime = self._get(request)
        if runtime.observer_attestation is None:
            raise HostBackendError("Cannot sign a receipt without verified independent observer attestation.")
        receipt = self.receipt_signer(request, output, evidence, runtime.observer_attestation)
        if not isinstance(receipt, dict) or not receipt:
            raise HostBackendError("Receipt signer returned an invalid receipt.")
        return receipt

    def verify_execution_receipt(self, request: AttemptRequest, receipt: dict[str, Any]) -> bool:
        return self.receipt_verifier(request, receipt) is True

    def quarantine_attempt(self, request: AttemptRequest, reason: str) -> None:
        self.quarantine(request, reason)
