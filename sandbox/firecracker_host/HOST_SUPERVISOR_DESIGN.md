# JARVIS Firecracker host supervisor design

Status: source-level implementation candidate with CI KVM/mTLS qualification.
The dedicated host service, production owner-key verifier, production certificate
issuer/revoker, and independently credentialed observer are not provisioned.
This document does not authorize host purchase, provisioning, deployment, or
enabling generated-code execution.

## Security objective

Provide a dedicated, non-production Linux host that executes one approved JARVIS
mission in one fresh Firecracker microVM. The trusted supervisor, not the guest,
owns resource enforcement, network isolation, attempt fencing, evidence signing,
and teardown verification. Android/Worker services remain control planes only.

## Trust boundaries

1. **Control plane (untrusted for isolation):** Android app, Worker, Brain,
   specialist agents, model output, GitHub content, and mission payloads.
2. **Host supervisor (trusted computing base):** small root-owned service with
   a fixed executable/configuration, pinned receipt-signing key, and no model
   supplied commands or paths.
3. **Guest VM (hostile):** treat the guest kernel, guest userspace, build scripts,
   tests, dependencies, and every repository file as attacker-controlled.
4. **Independent lifecycle observer:** host-side component outside the guest
   cgroup/namespace that records VM identity, cgroup membership, process state,
   TAP/netns state, and teardown completion.

No guest-generated status, exit code, or self-reported cleanup is accepted as
proof of isolation or destruction.

## One-attempt lifecycle

1. The source request path now has an owner-approved workspace builder and
   adapter. A future host service must receive the request over an authenticated
   local Unix socket, reject unknown fields/replay/stale fencing, and require a
   persisted direct owner-signed approval bound to the exact workspace digest,
   allowed paths, command profile, resource limits, and deny-all network policy.
   The mission ledger can persist a short-lived approval; the host request
   builder verifies its signature against a pinned owner key before registering
   it in the one-time attempt ledger.
2. Atomically claim the one-time attempt/fencing token in durable host state.
   A retry must use a new attempt ID and fresh approval binding.
3. Validate the manifest and all file bytes. Stage only regular files into a
   newly created private attempt directory using dirfd-relative operations and
   no-follow flags. Reject archive links, special files, duplicate/case-colliding
   paths, hardlinks, and path races. Never mount the host repository directly.
4. Create a dedicated cgroup v2 subtree before launching any guest-related
   process. Apply hard CPU, memory, pids, I/O, and disk limits; verify readback.
   The supervisor must fail closed if any controller is absent or limits differ.
5. Create a dedicated network namespace and TAP device with no default route,
   no DNS, no forwarding, and nftables default-drop ingress/egress. Verify
   policy from the host namespace. Do not attach a control-plane credential,
   cloud metadata route, host socket, or host filesystem to the guest.
6. Launch a fresh Firecracker process through the jailer with a pinned,
   reviewed configuration. Use a minimal read-only guest root image, per-attempt
   workspace/output disks, and a separate read-only credential disk. The guest
   service now starts the fixed mTLS agent; host access is limited to the
   authenticated AF_VSOCK endpoint through Firecracker's Unix-socket proxy.
   CI KVM smoke uses disposable certificates and does not qualify production
   certificate issuance or host key custody.
7. The mTLS guest agent accepts only the fixed Python test/compile profiles
   selected by the trusted supervisor. It does not accept arbitrary shell
   strings. The guest fixed-profile executor verifies OS confinement and the
   read-only credential mount before execution. The current transport caps
   responses at 64 KiB and command execution at 60 seconds; broader profiles
   remain unsupported.
8. The host now has an immutable output-quarantine component: it stores bounded
   UTF-8 guest output under a private host-owned root, prevents overwrite, and
   rechecks ownership, mode, length, and SHA-256 during decoding. The workspace
   adapter binds decoded output to the supervisor-signed receipt. Never
   automatically apply a patch or commit it.
9. Terminate the Firecracker process group, kill all remaining cgroup processes,
   remove TAP/netns resources, close all descriptors, and delete ephemeral
   disks/staging. An independent host observer must verify: VM process absent,
   cgroup populated=0, no descendant processes, TAP/netns removed, and no
   writable guest mounts remain.
10. Sign a canonical receipt with a host-held key only after all checks pass.
    If cleanup is uncertain, signing fails, the host crashes, or any limit/policy
    cannot be read back, mark the attempt quarantined and execution unavailable.

## Required host controls

- Dedicated non-production Linux host, no personal workloads and no production
  credentials.
- Secure boot / measured boot where available; patched kernel and Firecracker;
  root-owned immutable supervisor binary/config; restricted service account.
- Firecracker jailer, KVM, cgroup v2 CPU/memory/pids/io controllers, separate
  mounted staging filesystem, dedicated scratch storage, nftables, network
  namespaces, TAP isolation.
- No outbound network by default. If a future task genuinely requires network,
  use a separately reviewed allowlist proxy with no ambient credentials; never
  enable general guest egress.
- No SSH agent, cloud credentials, GitHub token, Supabase key, Android signing
  key, environment secrets, or host home directory in the guest.
- Independent monitoring and append-only audit records outside guest control.
- Rate, concurrency, disk, memory, CPU, wall-clock, and output quotas enforced
  by the host, not by Python code inside the guest.

## Failure handling

Any timeout, host restart, lost heartbeat, malformed guest message, quota
mismatch, signature error, unexpected process, policy drift, or incomplete
teardown transitions the attempt to `QUARANTINED`. The host stops accepting
new execution requests until a trusted cleanup/reconciliation pass proves the
old attempt is gone. No fallback to Termux, Android, GitHub runner shell, or
another non-isolated host is allowed.

## Acceptance gates before enabling execution

- Host build and configuration are reproducible and reviewed.
- Adversarial tests prove default-deny egress, no secret exposure, no host
  filesystem access, cgroup quota enforcement, PID cap, wall-clock kill,
  output/disk caps, replay rejection, crash recovery, and complete teardown.
- A separate observer proves process-tree and resource cleanup independently.
- Receipt signature verification uses a pinned key and canonical schema.
- Repeated destructive tests leave no process, mount, namespace, TAP device,
  cgroup, or writable scratch resource behind.
- Security review signs off the exact host image, kernel, Firecracker version,
  supervisor commit, guest image, and configuration digest.
- Redmi Note 13 4G integration acceptance verifies the phone can submit a
  mission and receive evidence without ever executing repository code locally.
- Execution remains disabled until all gates are evidenced and the owner
  separately approves enabling the backend.

## Cost and authorization boundary

Source components and CI qualification do not provision a host. Before any
host is purchased or provisioned, present a provider-neutral bill of materials,
expected monthly cost, storage/egress costs, operational burden, threat model,
and teardown/backup plan for owner review.
A request to fix the software is not authorization to spend money or deploy
infrastructure. No paid resources are created by this document.
