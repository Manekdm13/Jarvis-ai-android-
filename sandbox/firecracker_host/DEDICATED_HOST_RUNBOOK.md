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


## Separately credentialed observer service increment

The branch now includes:
- `observer_service.py`: a bounded Unix-domain IPC service that checks Linux
  `SO_PEERCRED`, reads teardown state through the read-only observer, and signs
  canonical evidence with an Ed25519 key through a fixed OpenSSL executable.
- `observer_client.py`: a host-side client that sends a fresh 256-bit nonce,
  binds the response to the attempt, checks the pinned observer/key identifiers,
  and delegates detached-signature verification to the pinned-key verifier.
- `systemd/jarvis-firecracker-observer.service`: a separate `jarvis-observer`
  identity with a dedicated runtime directory, read-only kernel views, no
  network address families, and a private signing-key path.

Provisioning must create the `jarvis-observer` and `jarvis-host` accounts/groups,
install the observer Ed25519 private key as observer-owned mode 0400, install the
matching public key in the host verifier's pinned trust store, and restrict the
observer socket to the host service group. The observer key must never be mounted
into the guest, staging workspace, or host launcher filesystem namespace.

The service deliberately defaults to observer ID `host-observer-unqualified`.
That means it can produce independently signed observations but cannot cause
the supervisor to issue a success receipt. Only after an external qualification
process verifies process identity/start-time, cgroup membership, namespace inode,
TAP identity, mount references, service isolation, key custody, replay resistance,
and failure/restart behavior should a new qualified observer ID and pinned key
be approved. The present observer still needs stronger kernel-state checks and
a dedicated-host adversarial qualification run.

## Integration caveats

- The observer client is designed to be injected as both
  `teardown_observer=client.observe` and
  `verify_observer_attestation=client.verify` in the host backend.
- The mTLS guest transport is injected as
  `guest_runner=make_guest_runner(transport)`. TLS contexts must load separate
  client/server certificates, trust the pinned issuing roots, and enforce
  the configured peer certificate SHA-256 pins. Certificates and private keys
  require explicit rotation/revocation procedures.
- Firecracker host-side vsock uses the per-VM Unix socket and CONNECT/OK port
  handshake; the guest endpoint listens on AF_VSOCK. Do not attempt to open
  AF_VSOCK directly from the host process.
- Guest CID allocation currently checks collisions among the supervisor's
  in-memory active attempts. It is not restart-safe; persistent reservation and
  reconciliation are mandatory before concurrent production use.
- No command profile is enabled by this increment. The guest handler must be
  built from a fixed allowlist and run under the guest's own capability,
  seccomp, mount, and resource restrictions.


## Immutable guest image build increment

`build_guest_image.py` now builds an ext4 rootfs image from a pre-prepared,
root-owned guest filesystem and copies a hash-pinned kernel into a private
output directory. It verifies the kernel SHA-256 and a deterministic rootfs
tree digest, rejects symlinks, special files, hardlinks, writable/set-id entries,
credential directories and private-key/keystore files, requires executable
`/sbin/init` and `/usr/lib/jarvis/guest-vsock-agent`, disables the ext4 journal,
and emits a root-owned mode-0400 image pair plus a hash manifest. Existing
artifacts are never overwritten.

This is the reproducible image-packaging step, not a supplied bootable kernel
or a fully qualified guest distribution. An administrator must still prepare
and pin a compatible Firecracker Linux kernel and minimal rootfs containing a
real init, the guest AF_VSOCK agent, required runtime libraries, and a fixed
allowlisted command handler. The build tool does not fetch or compile a kernel,
install packages, or invent missing guest binaries. The resulting image must
be boot-tested on the dedicated KVM host and its manifest independently signed
and pinned before use.


## Guest command agent increment

The immutable image source must now contain the real guest runtime:
`/usr/bin/python3`, executable `/usr/lib/jarvis/guest-vsock-agent`, and the
`guest_agent.py`, `vsock_transport.py`, and `guest_init.py` modules beneath
`/usr/lib/jarvis/sandbox/firecracker_host/`. The image builder refuses to
produce an image without these files and accepts only safe relative symlinks
that resolve within the rootfs.

The guest agent exposes only the fixed `python-tests` profile. It does not
accept shell commands, executable paths, arbitrary environment variables, or
working directories from the host request. It uses a fresh process group,
minimal environment, guest-side CPU/file/process/file-descriptor limits,
bounded wall clock, and a 64 KiB output ceiling. Unsupported profiles fail
closed. The host still enforces the VM-level cgroup, disk, network, and teardown
boundaries; guest-side limits are defense in depth, not a substitute.

Per-attempt TLS material is not baked into the immutable image. The host must
provide guest certificate/key, host CA, and host client certificate on a
read-only per-attempt credential drive mounted at
`/run/jarvis/credentials`. The guest pins the host client certificate and
requires mutual TLS. The host pins the guest certificate and verifies its
certificate chain and expected DNS identity. Certificate issuance, credential
drive creation/mounting, revocation, and rotation still require implementation
and dedicated-host testing.


## Durable guest CID reservation requirement

The host backend now requires an injected `DurableGuestCidRegistry`; there is
no in-memory allocation fallback. Provision its SQLite database on a dedicated
root-owned (or dedicated service-identity-owned), mode-0700 directory on
persistent local storage, with the database file mode 0600. The database must
not be placed inside a guest, staging workspace, jail, or ephemeral filesystem.
SQLite immediate write transactions serialize reservations across concurrent
host processes, and reservations survive supervisor restarts.

The host reserves a CID after consuming the durable attempt claim and before
creating the VM. A failed reservation blocks launch. A reservation is released
only after the independent observer's attestation has passed pinned-key
verification and all teardown evidence is complete. If observer verification,
teardown, or release fails, retain the reservation and quarantine the attempt;
do not manually recycle that CID until an administrator has independently
reconciled the VM and its kernel resources. Back up and protect this database
as security-critical host state. The database is not itself a substitute for
the durable attempt-fencing ledger or dedicated-host recovery qualification.
