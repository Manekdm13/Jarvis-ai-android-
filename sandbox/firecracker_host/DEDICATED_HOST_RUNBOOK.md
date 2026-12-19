# Firecracker dedicated-host runtime work

## Implemented in this branch

- A strict Firecracker jailer process launcher that uses a non-root guest UID/GID,
  a delegated cgroup-v2 subtree, and a named network namespace.
- A bounded HTTP client for the Firecracker Unix-domain API and VM configuration, including a dedicated vsock UDS endpoint.
- A bounded host-side vsock guest RPC transport with the Firecracker CONNECT handshake, length-prefixed JSON frames, attempt/workspace binding, and no TAP/TCP fallback.
- A wall-clock watchdog that requests termination of the jailed process group.
- A read-only teardown observer that inspects host process, cgroup,
  network-namespace, TAP, and jail-root state (not yet separately credentialed).
- Bounded guest-init request/response helpers tied to attempt and workspace digests, including an AF_VSOCK listener helper and a one-connection guest service helper that requires an injected allowlisted executor.
- A single-attempt guest daemon, fixed `python-tests` / `python-compile` argv profiles, bounded output collection, and a systemd unit requiring non-root identity, `NoNewPrivileges`, seccomp, zero capabilities, read-only `/workspace`, writable `/output`, and AF_VSOCK-only network family access.
- `build_guest_image.sh` now defines a pinned Debian 13 snapshot build for an amd64 kernel, initramfs and ext4 rootfs, installs the guest Python package and systemd unit, creates the unprivileged service account, seeds virtio/vsock modules into initramfs, and emits SHA-256 manifests. CI checks the builder's shell syntax; the artifact itself has not yet been built or boot-tested. The host verifies that exact three-artifact manifest before staging the kernel/initramfs/rootfs. The host backend also builds per-attempt ext4 workspace and output disks, stages them into the jail, and attaches them as read-only `/dev/vdb` and writable `/dev/vdc`; the output filesystem root is owned by guest UID/GID 10001. The daemon binds attempt/workspace identity from the trusted kernel command line. The host now injects those exact identity values into Firecracker kernel arguments from the approved attempt request; the image builder installs the package into system site-packages for isolated `python -I -m` startup.
- A concrete HostBackend adapter that wires manifest staging, Linux resource creation,
  jailer launch, Firecracker API startup, guest-result validation, cleanup, and
  signature-verification hooks into AttemptSupervisor. When no custom guest runner is
  supplied, it now selects the bounded vsock transport by default; deployments still
  must provision the matching guest image and the authority-bearing host services.

These are host-runtime components, not proof that a dedicated host is deployed.
The adapter is present, but its authority-bearing dependencies (durable claim/fencing,
actual guest transport, separately credentialed observer, pinned observer verifier,
receipt signer/verifier, and quarantine store) must be provisioned and tested on the
dedicated host. It is not wired into the production service or enabled for execution.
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

## Observer service installation checklist

The observer service is a separate process, not an in-process callback. On a dedicated
host, an administrator must:

1. Create the dedicated \`jarvis-observer\` user and \`jarvis-supervisor\` group. Run the
   supervisor as UID 0 only on the isolated host; the observer accepts only that peer UID.
2. Generate an Ed25519 keypair on the host. Keep the private key readable only by
   \`jarvis-observer\` (mode 0400 or 0600); pin the public key in the supervisor's
   root-owned configuration. Never copy the private key into the guest or Worker.
3. Install \`jarvis-observer.service\`, the Python package, and OpenSSL. Confirm the
   runtime socket is owned by \`jarvis-observer:jarvis-supervisor\` and mode 0660.
4. Configure the supervisor's \`ObserverAttestationClient\` with the socket path,
   expected observer UID, stable observer ID, and pinned public key. Wire its
   \`observe\` and \`verify_attestation\` methods into \`FirecrackerHostBackend\`.
5. Test wrong-peer rejection, key rotation, stale/replayed nonce rejection, missing
   procfs/cgroup visibility, observer crash, socket replacement, and failed signature
   verification. Every uncertainty must quarantine the attempt.

The service code and unit tests do not provision these operating-system identities,
keys, permissions, or production host configuration.

## Still required before execution can be enabled

- Complete and provision a production HostBackend: durable attempt claim/fencing,
  secure staging into the jail, cgroup and netns creation, jailer launch, API
  configuration, guest start, bounded result collection, and cleanup.
- Provision and mount kernel/rootfs/workspace/output drives inside the jail with
  read-only inputs and a bounded writable output disk. Validate image ownership,
  hashes, file types, and mount flags.
- Run `build_guest_image.sh` in a disposable, network-restricted image-builder with a reviewed Debian snapshot mirror; independently verify the resulting kernel/rootfs SHA-256 manifest and kernel config. The script is a reproducible build recipe, not a claimed image artifact. Then boot it on a dedicated KVM/Firecracker host and verify device enumeration, ext4 mounts, AF_VSOCK handshake, systemd sandbox state, timeout/output enforcement, and full teardown attestation.
- Qualify the guest systemd restrictions and both fixed profiles inside a real Firecracker VM. Confirm seccomp mode, no-new-privileges, zero effective capabilities, UID, mount flags, AF_VSOCK connectivity, timeout termination, and output cap at runtime. CI validates policy checks and fixed argv only; it does not establish the guest image or kernel enforcement.
- Make the observer check the exact VM PID/start-time identity, cgroup membership,
  namespace inode, TAP ifindex, mountinfo, and jail root using kernel state; sign
  its own observation with a key unavailable to the launcher. Implement the observer
  service and its authenticated IPC, not just the adapter callback.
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
