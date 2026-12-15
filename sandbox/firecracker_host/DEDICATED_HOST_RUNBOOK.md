# Firecracker dedicated-host runtime work

## Implemented in this branch

- A strict Firecracker jailer process launcher that uses a non-root guest UID/GID,
  a delegated cgroup-v2 subtree, and a named network namespace.
- A bounded HTTP client for the Firecracker Unix-domain API and VM configuration.
- A wall-clock watchdog that requests termination of the jailed process group.
- A read-only teardown observer that inspects host process, cgroup,
  network-namespace, TAP, and jail-root state (not yet separately credentialed).
- A bounded guest-init request/response contract tied to attempt and workspace digests.
- A concrete HostBackend adapter that wires manifest staging, Linux resource creation,
  jailer launch, Firecracker API startup, guest-result validation, cleanup, and
  signature-verification hooks into AttemptSupervisor.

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

- Complete and wire a production HostBackend: attempt claim/fencing, secure staging
  into the jail, cgroup and netns creation, jailer launch, API configuration,
  guest start, bounded result collection, and cleanup.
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


## AF_VSOCK transport increment

The feature branch now contains a host-side Firecracker-vsock client and a
one-request guest endpoint using mutual TLS over the Firecracker vsock device.
The host connects to the per-VM Unix socket exposed by Firecracker, performs
the documented `CONNECT <port>\n` / `OK <port>\n` proxy handshake, then
validates the pinned guest certificate before sending the bounded request.
The guest requires and pins the host client certificate. Both sides use
length-prefixed frames capped at 64 KiB, and guest requests remain bound to the
attempt ID and workspace digest.

The Firecracker API adapter now configures the vsock device before
`InstanceStart`, and the host backend derives a deterministic per-attempt CID
with in-process collision checks. A host integration must still reserve/reconcile
CIDs durably across supervisor restarts before concurrent production use.

This is an implementation increment, not an operational claim. The guest TLS
certificate/key, host client certificate/key, trust roots, and guest server
entrypoint must be provisioned into the immutable image/host with explicit
rotation and revocation. The current guest endpoint accepts an injected
allowlisted command handler; it does not yet supply a qualified command runtime.
Mutual TLS authenticates the channel endpoints but does not attest guest kernel
integrity. The host must continue to rely on the independent observer and
pinned signed teardown evidence.
