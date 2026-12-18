# Firecracker dedicated-host runtime work

## Implemented in this branch

- A strict Firecracker jailer process launcher that uses a non-root guest UID/GID,
  a delegated cgroup-v2 subtree, and a named network namespace.
- A bounded HTTP client for the Firecracker Unix-domain API and VM configuration, including a dedicated vsock UDS endpoint.
- A mutually authenticated TLS guest transport over Firecracker vsock, with pinned peer-certificate fingerprints, bounded length-prefixed frames, attempt/workspace binding, and no TAP/TCP fallback. The Firecracker proxy handshake validates its assigned host-side port range.
- A wall-clock watchdog that requests termination of the jailed process group.
- A read-only teardown observer plus a separate Unix-socket observer service/client. The service checks peer UID credentials and signs nonce-bound evidence with an Ed25519 key. A deployment-specific observer identity is now mandatory and must match the client-pinned identity/key; naming the observer does not itself qualify its host controls.
- Bounded guest-init request/response helpers and an mTLS AF_VSOCK guest agent with a fixed command-profile allowlist. Guest and host certificates, trust roots, credential delivery, rotation, and revocation still require dedicated-host provisioning.
- A single-attempt guest daemon, fixed `python-tests` / `python-compile` / `worker-specialists` argv profiles, bounded output collection, and a systemd unit requiring non-root identity, `NoNewPrivileges`, seccomp, zero capabilities, read-only `/workspace`, writable `/output`, and AF_VSOCK-only network family access.
- `build_guest_image.sh` now defines a pinned Debian 13 snapshot build for an amd64 kernel, initramfs and ext4 rootfs, installs the guest Python package and systemd unit, creates the unprivileged service account, seeds virtio/vsock modules into initramfs, and emits SHA-256 manifests. CI checks the builder's shell syntax; CI now builds and boots the immutable image in its ephemeral KVM qualification job; the dedicated production host image still requires separate administrator-controlled provisioning. The host verifies that exact three-artifact manifest before staging the kernel/initramfs/rootfs. The host backend also builds per-attempt ext4 workspace and output disks, stages them into the jail, and attaches them as read-only `/dev/vdb` and writable `/dev/vdc`; the output filesystem root is owned by guest UID/GID 10001. The daemon binds attempt/workspace identity from the trusted kernel command line. The host now injects those exact identity values into Firecracker kernel arguments from the approved attempt request; the image builder installs the package into system site-packages for isolated `python -I -m` startup.
- A concrete HostBackend adapter that wires manifest staging, Linux resource creation,
  jailer launch, Firecracker API startup, guest-result validation, cleanup, and
  signature-verification hooks into AttemptSupervisor. The immutable guest now
  includes a fixed Node.js specialist profile with JITless mode enabled. The pinned Node build does not support a `--no-expose-wasm` flag, so WebAssembly API exposure is not claimed to be disabled. The backend now requires an explicitly injected mTLS guest runner and a durable SQLite CID registry; there is no plaintext transport or in-memory CID fallback. CID release is permitted only after pinned-key observer verification and complete teardown evidence.

These are host-runtime components, not proof that a dedicated host is deployed.
The adapter is present, but its authority-bearing dependencies (durable claim/fencing,
guest TLS credential delivery, separately credentialed observer qualification and pinned verifier,
receipt signer/verifier, durable attempt fencing, and quarantine store) must be provisioned and tested on the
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
   and protected authenticated IPC. The observer systemd unit receives only
   `CAP_SYS_PTRACE` (no root UID, `CAP_SYS_ADMIN`, or write capability) because
   Linux procfs ptrace access checks otherwise prevent its separate UID from
   inspecting other processes' `cmdline` and `mountinfo`; startup explicitly
   fails if this capability is absent. Review this capability as a sensitive
   process-inspection permission during host qualification. Provision `/etc/jarvis-observer/observer.env`
   as root-owned mode 0600 with a unique `JARVIS_OBSERVER_ID=jarvis-host-observer-<deployment-id>`;
   provision the Ed25519 private key as mode 0400 owned by `jarvis-observer`.
   The observer must not trust launcher-provided booleans or a launcher-generated receipt.
8. Three distinct Ed25519 private signing keys held by the sandbox attestor, owner
   approval authority, and permission authority. JARVIS receives only their
   root-owned, non-writable public-key files and verifies signatures with the
   pinned `/usr/bin/openssl`; it must never receive the private keys.

## Android-to-host control-plane milestone

The Android application currently stores an explicitly approved self-improvement mission in its
Keystore-protected mission ledger. It must not send that mission through the legacy Termux
device queue: Termux pairing is a separate trust domain and does not establish the dedicated
Firecracker host's identity, isolation, or receipt authority.

Before the Android app may submit work to this host, commission all of the following as one
separate control-plane capability:

- A host identity and enrollment protocol distinct from the Termux device key, with Android
  signing keys held in Android Keystore and revocation checked on every request.
- An authenticated, replay-resistant HTTPS control plane that binds the owner, mission,
  dispatch, timestamp, nonce, and immutable payload digest; retries must be idempotent.
- A dedicated host service with durable queue/attempt state and fail-closed forwarding into
  the already-qualified `AttemptSupervisor`; the Cloudflare Worker must never run guest
  commands or accept model-generated shell/argv data.
- A fresh owner-signed grant for every exact attempt, binding the attempt/task IDs, staged
  workspace digest, fencing token, fixed command profile, allowed paths, and resource limits.
  Broad mission consent is not a substitute for this per-attempt signature.
- Signed completion receipts bound to the dispatch and attempt, verified teardown evidence,
  status reconciliation, revocation, cancellation, expiry, and duplicate/replay tests.
- A persistent administrator-provisioned KVM host, immutable guest artifacts, cgroup/network
  controls, separately credentialed observer, key custody, and dedicated-host adversarial
  qualification. Ephemeral GitHub KVM runs do not satisfy this requirement.

Until these gates are commissioned and independently tested, the Android command only persists
the approved mission and explains that it is waiting for host commissioning. It does not queue
work to Termux, consume a one-time execution approval, launch a local process, or claim that
repository code was executed. This is an intentional fail-closed state, not a completed remote
execution path.

## Still required before execution can be enabled

- Complete and provision a production HostBackend: durable attempt claim/fencing,
  secure staging into the jail, cgroup and netns creation, jailer launch, API
  configuration, guest start, bounded result collection, and cleanup.
- Provision and mount kernel/rootfs/workspace/output drives inside the jail with
  read-only inputs and a bounded writable output disk. Validate image ownership,
  hashes, file types, and mount flags.
- The CI qualification runs `build_guest_image.sh`, verifies the pinned kernel/rootfs manifest and kernel config, then boots that exact image under Firecracker/KVM and exercises the authenticated AF_VSOCK mTLS path with the `python-tests` profile. Inside the guest, that profile runs the real evaluator → capability-gap persistence → self-improvement hand-off acceptance tests, and a confined child process runs the bundled Worker specialist execution suite using pinned Node 24 in JITless mode. This exercises the three-engine coordinator and specialist suite inside the same guest trust boundary. It is real guest-boot evidence on an ephemeral GitHub runner, not proof of a persistent dedicated host. The `worker-specialists` profile was also exercised directly in an earlier real KVM/vsock qualification run; this expanded run exercises the same specialist suite as a confined child inside `python-tests`. The standalone `python-compile` profile remains allowlisted and unit-tested but still needs its own KVM boot. A dedicated-host qualification must repeat the checks with production-issued per-attempt credentials, administrator-provisioned cgroups/network namespace/TAP/jailer, independently credentialed observer and pinned receipt keys, including timeout/output enforcement and full teardown attestation.
- Qualify the guest systemd restrictions and each of the three fixed profiles inside a real Firecracker VM, using one fresh VM and one owner-approved command per attempt. Confirm seccomp mode, no-new-privileges, zero effective capabilities, UID, mount flags, AF_VSOCK connectivity, timeout termination, and output cap at runtime. CI now proves real KVM boots for the direct `worker-specialists` profile and the expanded `python-tests` profile (including the three-engine suite and a confined Node specialist child). The standalone `python-compile` profile still needs its own KVM execution.
- Complete dedicated-host observer qualification: the observer now receives and signs the exact jailer PID plus kernel start-time ticks and both the network and mount namespace inodes. The Firecracker jailer creates a private mount namespace before pivot_root; the observer scans process and per-thread namespace links and open FDs for retained references to both pinned namespaces, scans per-thread mount tables for residual jail mounts, and scans `/proc/PID/net/dev` for TAP interfaces moved into other namespaces; host backend rejects a receipt for a different process identity. Still qualify cgroup membership, TAP ifindex, mountinfo, and jail root checks; protected key custody; service isolation; replay resistance; and failure/restart testing. The service now fails startup without `CAP_SYS_PTRACE`, and its systemd unit grants only that capability to its separate non-root UID so cross-UID procfs inspection is possible without running the observer as root. The observer service now requires `JARVIS_OBSERVER_ID` from the root-provisioned `/etc/jarvis-observer/observer.env`; the service and client reject the old `host-observer-unqualified` sentinel. The observer still requires independent host qualification, key custody and evidence tests before its configured identity may be trusted.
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


## Newly integrated security components (not yet host-qualified)

- `cid_registry.py` provides cross-process SQLite CID leases with immediate transactions. Its persistent database must live outside the guest, jail, and ephemeral workspace on a private service-owned filesystem. Failed teardown or failed attestation must retain the lease. The attempt ledger now lists every claimed, active, teardown-pending, or quarantined attempt; production bootstrap refuses to accept new work while any remain unresolved, including after a supervisor restart. Administrator recovery must independently prove teardown before clearing those records.
- `vsock_transport.py` now requires a caller-supplied TLS client context with certificate verification and a pinned guest certificate fingerprint. The backend refuses to construct a plaintext transport automatically; production wiring must inject `make_guest_runner(...)` with separately provisioned certificates.
- `guest_agent.py` provides the reciprocal TLS server and fixed command allowlist. `build_guest_image.sh` installs `jarvis-guest.service` and an fstab entry for the read-only `/dev/vdd` credential drive; `FirecrackerHostBackend` creates and attaches that per-attempt image, while `PerAttemptGuestTLSAuthority` binds issuance, host pinning, execution and revocation. The KVM/vsock smoke job boots the immutable guest image and exercises mTLS with disposable CI certificates. Production certificate issuance, key custody, revocation service and dedicated-host qualification remain unprovisioned.
- `observer_service.py` and `observer_client.py` provide separate-UID Unix IPC and signed nonce-bound evidence. A deployment-specific observer identity is mandatory and pinned by the client; the identity is not itself proof of independent host qualification. The observer unit now requires only `CAP_SYS_PTRACE` for cross-UID procfs inspection and refuses startup when that capability is absent.
- Targeted Worker specialist self-improvement is routed to the fixed worker-specialists guest profile only when every changed Worker path is one of: worker/src/tool_registry.ts, worker/src/tool_router.ts, worker/src/core_tools.ts, worker/src/food_science_tools.ts, or the specialist integration test itself. This narrow route requires the source-and-test acceptance check and one owner-approved fixed-profile attempt. Changes to any other Worker file continue to require the full Worker test/typecheck suite and remain blocked in the guest until that broader suite is separately qualified. Mixed Worker/Python or Android changes likewise require multiple validation profiles and cannot be represented as a single specialist pass.
- The three-engine orchestrator still accepts its approved isolated executor as an injected callback. The Firecracker backend is not yet wired as that production executor; the application remains fail-closed and source-code execution remains disabled.
- The former symmetric HMAC verifier has been replaced with Ed25519 public-key-only verification. Provision `JARVIS_SANDBOX_ATTESTATION_PUBLIC_KEY_FILE`, `JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE`, and `JARVIS_OWNER_PERMISSION_GRANT_PUBLIC_KEY_FILE` as absolute root-owned, read-only PEM public-key files in root-owned non-writable directories. Keep each corresponding private key in its independent signing authority. Permission bundles remain in `JARVIS_OWNER_PERMISSION_GRANTS_FILE`.
- Capability trust verification now uses pinned Ed25519 public-key files (`JARVIS_SANDBOX_ATTESTATION_PUBLIC_KEY_FILE`, `JARVIS_OWNER_APPROVAL_PUBLIC_KEY_FILE`, `JARVIS_OWNER_PERMISSION_GRANT_PUBLIC_KEY_FILE`). No symmetric signing secret is loaded into the JARVIS verifier. The owner permission bundle remains at `JARVIS_OWNER_PERMISSION_GRANTS_FILE`.
