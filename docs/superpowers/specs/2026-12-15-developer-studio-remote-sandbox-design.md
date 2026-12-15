# Developer Studio remote sandbox design

**Status:** Proposed; documentation only. No runtime is enabled by this design.
**Date:** 2026-12-15
**Related:** GitHub issue #245; PRs #240–#244.

## Intent

Give JARVIS Developer Studio a safe way to build, test, repair, and verify a proposed software improvement, then let Brain use the verified capability in a real multi-specialist mission. Model-authored code and repository-controlled build/test hooks are hostile input.

The existing encrypted Android mission/attempt state and supervisor remain the authority for owner approval, scope, expiry, cancellation, and durable progress. The execution service is an untrusted-workload boundary, not an authority.

## Goals

- Execute each approved attempt in a fresh, isolated remote VM.
- Keep repository write credentials, signing keys, app tokens, provider keys, and production credentials outside the workload.
- Stage only explicitly approved files, bound by path, count, and byte limits.
- Deny network egress by default.
- Enforce VM CPU, memory, disk, and wall-clock ceilings; cap output in the trusted supervisor.
- Destroy the entire VM on every terminal path and verify it is stopped before recording teardown success.
- Persist immutable, independently checkable execution evidence and artifacts.
- Run a real end-to-end improvement mission: evaluator identifies a specialist gap, an isolated attempt modifies source and tests, acceptance checks execute in isolation, bounded repair occurs after a deliberate failure, the evidence is persisted, and a later Brain mission uses the verified capability.
- Keep execution fail-closed until every mandatory runtime property is demonstrated.

## Non-goals

- Running generated code on Android, in the app process, in Termux, or in the host checkout.
- Giving the sandbox access to the user's phone, private files, credentials, GitHub write tokens, signing material, or production services.
- Automatic merge, release, APK installation, or deployment.
- Treating a passing command exit code or a Git worktree as proof of correctness or isolation.

## Threat model

Assume generated code, imported files, dependency hooks, build scripts, test discovery, compiler plugins, and all sandbox output are malicious. They may attempt command injection, path traversal, symlink/hard-link escapes, credential discovery, network exfiltration, fork bombs, memory/disk exhaustion, daemonization, session escape, output flooding, stale callback replay, and survival after cancellation or supervisor loss.

Trusted components are limited to the authenticated Worker dispatcher, persisted approval envelope, encrypted Android mission/attempt ledger, typed staging broker, provider control plane, and independently observed provider lifecycle state.

## Approaches considered

### A. Cloudflare Sandbox / Containers — control plane only; not qualified for hostile execution

Cloudflare remains a candidate for the authenticated Worker/ Durable Object orchestration layer, but **must not execute model-generated code** under the current threat model.

Cloudflare's official security guidance states that every process in a deployed sandbox has the same Linux capabilities as root and can switch back to root. It explicitly says a separate Linux user does not restrict access to files. The command API also states that `exec().kill()` signals only the process started by `exec()`; child processes may survive, and `exec()` has no built-in hard timeout. Published instance limits cover vCPU, memory, and disk, not a non-bypassable PID ceiling.

References:
- https://developers.cloudflare.com/sandbox/concepts/security/
- https://developers.cloudflare.com/containers/guides/execute-commands/
- https://developers.cloudflare.com/containers/platform/limits/

The whole-VM `destroy()` operation and stopped-state inspection are useful lifecycle controls, but they do not compensate for a root-capable workload with no proven process-count ceiling. A guest-side `ulimit` or writable cgroup cannot be accepted as an immutable control when hostile code can regain root.

**Decision:** Cloudflare can broker tickets, approvals, receipts, and lifecycle requests, but the execution adapter stays disabled. Reconsider only if Cloudflare demonstrates a provider-enforced per-workload PID ceiling and a non-bypassable capability boundary.

### B. Vercel Sandbox

Use the Vercel Sandbox SDK for one ephemeral Firecracker microVM per attempt, with `persistent: false`, a short timeout, and `networkPolicy: "deny-all"`.

Why it is not selected: it offers a strong microVM boundary and a clear egress firewall, but introduces a second hosting/control plane next to the existing Cloudflare Worker. Its published sandbox limits do not currently establish the guest-level non-bypassable PID ceiling and capability boundary required here.

### C. Self-hosted Firecracker runner — strongest candidate, not yet qualified or approved for deployment

Operate a dedicated Linux/Firecracker service with a trusted host supervisor, per-attempt cgroups, PID ceilings, network namespaces, seccomp, and explicit teardown receipts. Use Firecracker's Jailer for each microVM; the Jailer supports cgroup v2 and resource limits, creates a per-VM cgroup, drops Firecracker privileges, and sets up a chroot and namespaces. The guest OS must then run untrusted payloads in a separate non-root workload cgroup with a PID ceiling, no capabilities, no-new-privileges, and a read-only cgroup hierarchy.

References:
- https://github.com/firecracker-microvm/firecracker/blob/main/docs/jailer.md
- https://docs.kernel.org/admin-guide/cgroup-v2.html
- https://github.com/firecracker-microvm/firecracker/blob/main/docs/getting-started.md

Important distinction: the host cgroup around the Firecracker VMM limits host-side VMM resources; it does not by itself limit the number of guest processes. The PID ceiling must be enforced inside the guest by a trusted init/supervisor that the payload cannot modify, while the Firecracker boundary protects the host. A guest-kernel escape remains a separate high-severity threat requiring kernel patching and defense-in-depth.

Why it is not approved for deployment yet: JARVIS would need to operate and patch its own hypervisor hosts, jailer, guest kernel, image pipeline, networking, observability, and availability. This is a larger operational/security burden. A prototype requires a dedicated non-production host, a security review, and explicit authorization before provisioning or deploying infrastructure.


### D. Managed-provider screening (2026-12-15) — candidates, not yet qualified

A first-party documentation screen was performed to avoid prematurely committing JARVIS to an execution provider:

- **E2B:** its security page describes one Firecracker microVM per sandbox, with a separate kernel and no shared filesystem or memory between customer sandboxes. This is a promising isolation boundary. However, the reviewed public security page does not establish the required non-bypassable guest PID ceiling, exact per-attempt process-tree teardown receipt, or the complete adversarial evidence required by issue #245. E2B also asks customers to contact it before running tests against the service. **Disposition:** strongest managed-provider candidate for a vendor security questionnaire, but not qualified and no test/provisioning is authorized.
- **Modal Sandboxes:** its documentation describes gVisor isolation and supports block_network=True; outbound traffic is otherwise allowed by default. The reviewed networking/security documentation does not establish the required immutable PID ceiling and independently verifiable whole-workload teardown guarantee. **Disposition:** not qualified for this threat model on current public evidence.
- **Self-hosted Firecracker:** remains the most controllable candidate because the operator can implement the host jailer, guest trusted init, cgroup v2 PID controller, network namespaces, and independent VM lifecycle observer. This also creates the greatest operational burden and still requires adversarial qualification. It is the only current architecture candidate carried forward for a future prototype; this is not authorization to spend money, provision a host, run provider tests, or deploy anything.

References reviewed:
- E2B security: https://e2b.dev/security
- E2B enterprise/network controls: https://e2b.dev/enterprise
- Modal sandbox networking and security: https://modal.com/docs/guide/sandbox-networking
- Firecracker production host guidance: https://github.com/firecracker-microvm/firecracker/blob/main/docs/prod-host-setup.md

This is a documentation-only provider screen, not a security certification. Absence of a published guarantee is treated as unproven, not as proof that a provider lacks the control. No credentials were shared, no sandbox was created, and no provider was tested.

## Proposed architecture

1. **Authorize (Android supervisor):** validate the exact persisted approval envelope, expiry, allowed paths, resource ceilings, check profile, mission ID, and one-time fencing token. Persist each transition before acknowledging it.
2. **Broker (Worker):** accept only an authenticated, one-time, short-lived ticket bound to the mission, attempt, workspace digest, allowed check profile, and fencing token. Never accept caller-provided arbitrary command strings.
3. **Create (trusted Firecracker host controller):** the authenticated Worker/Durable Object may request execution, but it must not host the untrusted workload. A separately operated, dedicated non-production Firecracker host controller allocates a fresh microVM and unique per-attempt identity. Do not restore snapshots or reuse an identity. The guest starts with networking disabled; the host applies the approved resource envelope before the guest is allowed to run. This controller and host do not exist yet and must not be provisioned or deployed without a separate explicit owner approval and security review.
4. **Qualify (trusted launcher):** verify the required kernel PID controller and non-bypassable PID ceiling; apply no-new-privileges and drop capabilities for the untrusted workload. If any condition fails, destroy the VM and return `blocked_sandbox_unavailable`.
5. **Stage:** transfer only approved regular files. Reject absolute paths, traversal, symlinks, hard links, special files, duplicate/case-colliding paths, excessive file counts, and byte-budget violations. Verify a canonical manifest and digest inside the trusted broker.
6. **Execute:** run only fixed, server-owned validation profiles with exact argv, working directory, environment, and network policy. No model-supplied shell strings or executable paths. Keep all credentials out of the VM.
7. **Observe:** stream stdout/stderr with hard byte caps. Record bounded output digests, exit status, check profile, resource policy, VM identity, start/end times, fencing token, and termination reason.
8. **Terminate:** call whole-VM destroy on success, failure, timeout, cancellation, mission revocation, or supervisor uncertainty. Require the provider stop operation to complete and independently check `running === false` and `inspect() === null`. If state cannot be confirmed, quarantine and do not retry on that VM.
9. **Evaluate:** verify task-specific assertions, regression checks, changed-file scope, and output/artifact digests. A successful process exit alone is never success.
10. **Repair:** allow bounded repair only after concrete evaluator findings. Re-authorize and stage each attempt; reject empty/no-op patches and unchanged failing evidence.
11. **Persist and hand off:** persist an immutable execution receipt and accepted artifact manifest. A subsequent Brain mission may use the new capability only after evaluator approval and teardown evidence are both present.

## Required runtime qualification and adversarial tests

- Per-attempt identity: concurrent attempts cannot see each other's files, processes, network, or state.
- Network: DNS, IPv4/IPv6, metadata endpoints, loopback, and arbitrary egress denied; no secrets in the environment, process args, file mounts, or inherited descriptors.
- PID: prove a kernel-enforced PID ceiling; attempt to rewrite cgroup limits, fork beyond the ceiling, daemonize, and create a new session. The workload must not bypass the ceiling.
- Resources: CPU/vCPU, memory, disk, wall-clock, output bytes, staged input bytes, and artifact count remain bounded; supervisor remains responsive under fork/memory/disk/output pressure.
- Teardown: top-level process exits, child process ignores SIGTERM, process daemonizes, RPC result is lost, cancellation occurs, supervisor restarts, and VM destruction is requested. No workload may remain after confirmed VM destruction.
- Files: traversal, symlink races, hard links, special files, malformed archives, duplicate paths, oversized files, and digest mismatch are rejected.
- Replay: stale tickets, expired/revoked approval, mismatched digest, reused fencing token, and stale callbacks are rejected.
- Correctness: deliberate failing test, bounded repair, no-op patch, and subsequent real Brain multi-specialist mission using the verified capability.
- Recovery: provider unavailable, Worker restart, Durable Object restart, and ambiguous execution outcome all fail closed and reconcile without blind replay.

## Evidence and acceptance

A runtime is not accepted on mocked tests, a local Docker run, a Git worktree, or a green host/Termux test. Acceptance requires:
- a real deployed provider qualification run in a non-production test environment (deployment requires separate authorization);
- the complete adversarial matrix above, with captured provider state and independent teardown observations;
- exact CI run IDs and immutable execution receipts;
- a successful end-to-end improvement → verification → later Brain use case;
- Redmi Note 13 4G app acceptance for the Android-side approval, cancellation, and recovery flow.

Until all gates pass, the adapter must remain disabled and report `blocked_sandbox_unavailable`.

## Current verified state

- **Security decision update:** Cloudflare Sandboxes are not qualified for hostile generated-code execution because Cloudflare documents root capabilities for every process inside the sandbox; `exec().kill()` does not terminate child processes; and no provider-enforced PID ceiling is documented. Cloudflare remains a possible trusted orchestration layer only.
- Self-hosted Firecracker with a trusted guest supervisor and cgroup v2 PID ceiling is the strongest candidate to prototype, but no infrastructure has been provisioned and no deployment is authorized.

- PR #244 head `a6875aef72a9a12fd30985bea96fc55fc2eb4407` passed Worker typecheck, Android emulator smoke, live self-improvement integration, and Android debug build/UI verification in workflow run #2108 (`49383734342`). Live-browser and signed-installable-APK jobs were skipped.
- PRs #241–#243 provide the proposed encrypted approval/attempt control plane but remain unmerged.
- The 21-specialist roadmap and real sandbox-backed self-improvement execution remain incomplete.
- No sandbox runtime has been created or deployed by this design; no merge, APK release, installation, or deployment has occurred.

## Integration dependency

This design is intentionally stacked on `feat/brain-expanded-mission-execution` (PR #244), rather than directly on `main`. The live gateway integration run on the original `main` base exercised the older patch-normalization implementation and failed with corrupt multi-file patches. PR #244 contains the normalization regression fix and its live self-improvement integration run passed. Re-run the full PR validation on this stacked base before treating the design as ready for review. PR #244 must land first; this documentation PR remains draft and introduces no runtime execution capability.
