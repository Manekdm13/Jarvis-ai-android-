# Firecracker host prerequisite probe

This is a **read-only** qualification gate for a future, dedicated, non-production
Linux host. It is deliberately not an executor and cannot start a VM. The repository also contains a host-backend adapter and mTLS guest components, but this preflight does not instantiate or authorize them.

## Run

```sh
python3 sandbox/firecracker_host/preflight.py --json
```

The probe checks Linux architecture, root-owned service context, cgroup v2
controllers (CPU, memory, PID and I/O), recursive `cgroup.kill` support (Linux
5.14+), KVM device, minimum memory and a dedicated mounted staging filesystem
with free-space headroom, and the presence/version of Firecracker, jailer,
iproute2 and nftables.

## Important boundary

A passing result is only `candidate_host_ready_for_security_qualification`. The presence of the `pids` controller does not prove that a non-bypassable per-VM PID maximum has been configured.
It always returns `ready_for_execution=false` and `execution_enabled=false`.
It does **not** prove that the host enforces a PID ceiling, kills every process
on teardown, blocks metadata/network egress, prevents secret access, validates
staging manifests, or rejects stale fencing tokens. Those require a real host
controller, adversarial tests, independent receipts, and a separate security
review.

The probe makes no changes: it does not install software, modify cgroups or
firewall rules, create directories, launch Firecracker, or provision cloud
resources. Do not run it as a reason to enable the Termux/device fallback.

## Supervisor orchestration core

`supervisor.py` implements the host-side attempt state machine and ordering:
claim approval/fencing, stage verified inputs, establish a resource boundary,
launch a VM, quarantine outputs, terminate resources, independently observe
teardown, and only then sign a receipt. Any failure or incomplete teardown
quarantines the attempt. Its unit tests use a fake backend and validate only
the orchestration logic.

**This is not yet a provisioned production host supervisor.** A concrete
`FirecrackerHostBackend` adapter now connects staging, cgroup/network
boundaries, jailer/API launch, workspace/output/credential disks, mTLS guest
transport, teardown observation hooks, and receipt hooks to `AttemptSupervisor`.
The guest image mounts a per-attempt read-only credential disk and starts the
mTLS guest agent. CI now boots the immutable image under KVM and exercises the
mTLS AF_VSOCK path with disposable certificates.

The source tree also includes `PerAttemptGuestTLSAuthority` to bind one
per-attempt guest certificate to disk issuance, host pinning, execution, and
revocation; `OwnerApprovedWorkspaceRequestBuilder` to snapshot only signed
owner-approved paths and register the exact grant; `OutputQuarantiner` to
persist and re-verify bounded output; and `SupervisorWorkspaceAdapter` plus
`jarvis_firecracker_bootstrap.py` to connect the verified supervisor to the
workspace validation hook.

These are implementation candidates, not a production service. No dedicated
host, production owner-key verifier, production certificate issuer/revoker,
separately credentialed independent observer, or production receipt-signing
key is provisioned. The preflight remains permanently
`execution_enabled=false` until all host controls are independently
qualified and the owner separately approves enabling the backend.

## Durable approval/fencing ledger

`ledger.py` adds a host-local SQLite persistence primitive for already-verified
owner approvals. It atomically consumes a one-time fencing token, binds the
claim to attempt/task/approval/workspace digests, rejects token replay, persists
legal lifecycle transitions with compare-and-swap, and makes quarantine
terminal. The database must live in a pre-created service-owned 0700 directory
and is created with 0600 permissions and full synchronous commits.

This ledger does **not** verify the owner's identity or approval signature.
Only the trusted host service may call `register_verified_approval`, and only
after independently verifying the signed approval, expiry, command profile,
resource limits, exact path allowlist, and all digests. It is not yet wired to a
production host service. The `LedgerBoundBackend` decorator connects this ledger to the supervisor
contract: it persists claim, staging, confinement, launch, output quarantine,
teardown-pending, verified, and quarantined states around a future trusted
backend. Claim failures are quarantined before any resource teardown is
attempted. CI tests exercise persistence/replay and decorator ordering only;
they do not qualify a host or enable execution.

## Owner approval verification

`approval.py` validates a short-lived, detached-signature owner approval
before allowing it into the durable ledger. The signed scope includes owner,
attempt/task identity, workspace digest, one-time fencing token, fixed command
profile, explicit path allowlist, exact resource limits, and deny-all network
policy. It rejects unknown fields, wrong pinned key IDs, bad signatures,
expired/future/overlong approvals, unsafe paths, unapproved command profiles,
and limits above hard caps.

The signature verifier is an injected callback and must use the pinned owner's
real asymmetric public key (for example Ed25519). The mission ledger can persist
a short-lived execution approval after owner consent, but persistence is not
verification: `OwnerApprovedWorkspaceRequestBuilder` recomputes the exact
workspace digest and the host verifier must check the signature before
registering it in the same one-time ledger used by the supervisor. CI uses a
test verifier only; no production owner key is embedded in the repository. A
trusted host service must still authenticate the caller and protect the pinned
key/configuration.

## Receipt verification ordering

The supervisor now requires the backend to verify the detached receipt against
its pinned supervisor public key after signing and before the attempt can enter
the `VERIFIED` state. The ledger decorator persists `VERIFIED` only after
that verification succeeds. A missing/invalid receipt or verifier failure
routes the attempt to terminal quarantine. Test backends use a deliberately
non-production verifier; a real host adapter must call
`validate_execution_receipt` with the exact approved identities, quotas,
required checks, and pinned public-key verifier.

## Linux host resource primitives (not yet a VM backend)

`linux_resources.py` adds a concrete, fail-closed host primitive for creating
per-attempt cgroup-v2 CPU/memory/PID limits and a dedicated network namespace
with a TAP interface and nftables input/output/forward default-drop chains.
It requires an administrator-created, root-owned delegated cgroup subtree;
it never enables global controllers or changes host firewall policy. It reads
back the configured cgroup limits and namespace firewall rules before returning
a boundary. Resource names are derived only from validated attempt IDs.

The unit tests use a fake command runner and temporary files. They do not run
privileged commands or qualify a real kernel/host. The manager currently does
not apply cgroup I/O or filesystem disk quotas, launch Firecracker through the
jailer, configure a guest, bind the VM process into its cgroup before execution,
or provide an independent teardown observer. Its local observations are
explicitly marked non-independent and unqualified. Therefore it cannot be
wired into the execution path, and the global execution gate remains disabled.
