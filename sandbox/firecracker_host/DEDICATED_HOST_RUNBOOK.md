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

## Still required before execution can be enabled

- Complete and provision a production HostBackend: durable attempt claim/fencing,
  secure staging into the jail, cgroup and netns creation, jailer launch, API
  configuration, guest start, bounded result collection, and cleanup.
- Provision and mount kernel/rootfs/workspace/output drives inside the jail with
  read-only inputs and a bounded writable output disk. Validate image ownership,
  hashes, file types, and mount flags.
- Implement guest init in the actual immutable guest image: mount only approved
  drives, drop capabilities, set no-new-privileges, apply seccomp, run only an
  allowlisted command profile, enforce output limits, and return a digest-bound
  result over an authenticated, bounded host/guest channel. Implement and qualify
  the matching host-side guest_runner transport (prefer a tightly scoped vsock
  channel; do not route through the network interface).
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
