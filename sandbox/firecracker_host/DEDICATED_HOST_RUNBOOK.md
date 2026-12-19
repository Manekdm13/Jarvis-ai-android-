# Firecracker dedicated-host runtime work

## Implemented in this branch

- A strict Firecracker jailer process launcher that uses a non-root guest UID/GID,
  a delegated cgroup-v2 subtree, and a named network namespace.
- A bounded HTTP client for the Firecracker Unix-domain API and VM configuration, including a dedicated vsock UDS endpoint.
- A bounded host-side vsock guest RPC transport with the Firecracker CONNECT handshake, length-prefixed JSON frames, attempt/workspace binding, and no TAP/TCP fallback.
- A wall-clock watchdog that requests termination of the jailed process group.
- A read-only teardown observer plus a separate observer IPC service. The service checks Linux peer credentials, signs canonical teardown evidence with an observer-only Ed25519 key, binds each response to a one-use nonce and attempt ID, and exposes only a bounded Unix-domain socket protocol. The supplied systemd unit runs it as `jarvis-observer`, distinct from the root supervisor. Deployment must still provision the service account, group, keypair, socket policy, and pinned public key.
- Bounded guest-init request/response helpers tied to attempt and workspace digests, including an AF_VSOCK listener helper and a one-connection guest service helper that requires an injected allowlisted executor.
- A single-attempt guest daemon, fixed `python-tests` / `python-compile` argv profiles, bounded output collection, and a systemd unit requiring non-root identity, `NoNewPrivileges`, seccomp, zero capabilities, read-only `/workspace`, writable `/output`, and AF_VSOCK-only network family access.
`build_guest_image.sh` defines a pinned Debian 13 snapshot build for an amd64 kernel, initramfs and ext4 rootfs, installs the guest Python package and systemd unit, creates the unprivileged service account, seeds virtio/vsock modules into initramfs, and emits SHA-256 manifests. CI run #2633 built the image, checked its manifest, booted Firecracker v1.18.0 on a GitHub-hosted KVM runner, and passed one guest smoke test confirming the workspace was visible inside the microVM over vsock. This is a real ephemeral KVM smoke, not a dedicated-host qualification and not proof of the full guest systemd policy. The host verifies the three-artifact manifest before staging kernel/initramfs/rootfs. The backend builds per-attempt ext4 workspace/output disks, attaches workspace read-only and output writable, and binds attempt/workspace identity into trusted kernel arguments.
- A concrete HostBackend adapter that wires manifest staging, Linux resource creation,
  jailer launch, Firecracker API startup, guest-result validation, cleanup, and
  signature-verification hooks into AttemptSupervisor. When no custom guest runner is
  supplied, it now selects the bounded vsock transport by default; deployments still
  must provision the matching guest image and the authority-bearing host services.

These are host-runtime components, not proof that a dedicated host is deployed.
The adapter and vsock transport are implemented, and durable attempt-ledger and owner-approval primitives exist. The observer IPC client/service now provides a concrete Ed25519 verification path, but its keypair and separate service identity are not provisioned. Production receipt signing/verification and quarantine storage remain injected host dependencies. The adapter is not wired into the production service or enabled for execution.
No source-code execution is enabled by adding these primitives.

## Required host provisioning

A dedicated Linux host must be provisioned by an administrator with:

1. KVM available and accessible only to the dedicated service.
2. Pinned, checksum-verified Firecracker and jailer binaries.
3. An immutable, minimal guest kernel and rootfs containing the guest init entrypoint.
4. A cgroup-v2 delegated subtree with cpu, memory, pids, and io controllers enabled.
5. A private network namespace and TAP lifecycle with no route, no DNS, and deny-all
   nftables policy independently read back before guest start.
6. A private jail/chroot base and separate unprivileged guest UID/GID.
7. A distinct observer service identity, read-only access to required kernel state,
   and protected authenticated IPC. The observer must not trust launcher-provided
   booleans or a launcher-generated receipt.
8. A pinned asymmetric signing key held outside the guest and unavailable to tasks.

## Still required before execution can be enabled

- Complete and provision a production HostBackend: durable attempt claim/fencing,
  secure staging into the jail, cgroup and netns creation, jailer launch, API
  configuration, guest start, bounded result collection, and cleanup.
- Provision and mount kernel/rootfs/workspace/output drives inside the jail with
  read-only inputs and a bounded writable output disk. Validate image ownership,
  hashes, file types, and mount flags.
- Rebuild the guest image on the dedicated, disposable, network-restricted image-builder; independently verify the kernel/rootfs SHA-256 manifest and kernel config. CI run #2633 proves one hosted KVM boot and one vsock workspace smoke only. Boot the image on the dedicated host and verify device enumeration, ext4 mounts, AF_VSOCK handshake, systemd sandbox state, timeout/output enforcement, and full teardown attestation.
- Qualify the guest systemd restrictions and both fixed profiles inside a real Firecracker VM. Confirm seccomp mode, no-new-privileges, zero effective capabilities, UID, mount flags, AF_VSOCK connectivity, timeout termination, and output cap at runtime. CI validates policy checks and fixed argv only; it does not establish the guest image or kernel enforcement.
- Extend observer qualification to bind the exact VM PID/start-time, cgroup membership,
  namespace inode, TAP ifindex, mountinfo, and jail root to the attempt. The Ed25519
  IPC service is implemented but must be installed under the separate service identity,
  its public key pinned in the supervisor, and its evidence independently exercised
  on the dedicated host. The observer must fail closed whenever kernel state is unreadable.
- Add host integration tests on a dedicated KVM runner that launch a real guest,
  verify deny-all egress, test resource exhaustion and timeout, kill the host
  supervisor mid-run, reboot/recover, and independently prove teardown.
- Demonstrate adversarial failure handling and a clean re-run after quarantine.

## Safety gate

Until all items above are implemented and the dedicated-host integration suite
passes, the runtime must remain disabled. GitHub-hosted CI and fake backends are
useful for unit tests only; neither qualifies a real Firecracker host. Do not fall
back to Termux, ordinary subprocess execution, containers, or an unconfined host
process.
