# Developer Studio: sandbox execution contract

Status: proposed engineering contract; no production code execution is enabled by this document.

## Decision

JARVIS must not execute model-authored project code on the Android host, in the normal app process, or in Termux merely because a command name is allowlisted. The current Developer Studio adapter correctly fails closed with blocked_sandbox_unavailable. Preserve that behavior until a runtime proves every mandatory isolation property below.

The Android isolatedProcess=true probe is evidence about a separate Android UID and permission boundary. It is not, by itself, a build sandbox: it does not establish resource quotas, reliable process-tree teardown, filesystem workspace mounting, package/dependency provisioning, or a supported build-toolchain. The probe's optional fixed-binary spawn result must not be interpreted as permission to execute arbitrary project commands.

## Threat model

Treat all generated or imported project content as hostile, including:
- build scripts, package lifecycle hooks, test discovery hooks, compiler plugins, Gradle plugins and wrappers;
- symlinks, hard links, path races, malformed archives and oversized inputs;
- processes that fork, daemonize, ignore termination, exhaust memory/disk/CPU, or attempt network access;
- environment, Git configuration, package-manager configuration, credentials and inherited file descriptors;
- stale worker processes surviving cancellation, app restart, timeout or mission replacement.

The trusted computing base is limited to the authenticated mission dispatcher, immutable approval record, workspace broker, sandbox supervisor, and the OS isolation primitive. Model output and project files are never trusted policy.

## Required execution lifecycle

1. Authorize: verify an authenticated user-approved mission, expiry, immutable allowed paths, file/byte budgets, permitted check profile, network policy, and resource ceilings. Reject changed or missing approval scope.
2. Stage: copy only approved workspace files into a fresh per-attempt directory. Reject symlinks and special files; resolve paths without following links; do not mount the repository checkout, home directory, app-private data, or credential stores.
3. Launch: create a new isolated execution identity/container for each attempt. The supervisor, not generated code, owns the process handle and cancellation token. Do not inherit environment variables or open descriptors except explicit read-only inputs and bounded output channels.
4. Constrain: enforce CPU time, wall-clock time, memory, process count, file size, total writable bytes, open descriptors, and output limits at the OS boundary. Apply a default-deny network policy. A userspace timeout alone is not a resource limit.
5. Execute: accept only named validation profiles whose exact argv, working directory, environment, and network policy are fixed by trusted code. Never accept shell strings, arbitrary executable paths, model-provided flags, or package-manager lifecycle commands outside the approved profile.
6. Observe: stream bounded stdout/stderr and structured exit evidence. Record attempt ID, sandbox identity, profile, resource ceilings, start/end times, termination reason, exit status, and source revision. Redact secrets before persistence.
7. Terminate: on completion, timeout, cancellation, crash recovery, or mission revocation, terminate the complete process tree/cgroup/container, wait for confirmed teardown, then remove writable state. If teardown cannot be confirmed, mark the attempt quarantined and refuse another attempt on that runtime.
8. Evaluate: distinguish static inspection, compilation, unit tests, integration tests, emulator tests, and device tests. A successful command is not proof of task correctness. Require task-specific assertions and regression checks; retain failed evidence.
9. Repair: permit bounded repair attempts only after evaluator findings identify a concrete failure. Each patch must pass path/secret/scope review before execution. Empty patches, no-op retries, malformed diffs, and unchanged failing evidence cannot count as progress.
10. Publish: create a draft PR only after all required checks pass and a human-readable evidence bundle is attached. Never merge, release, install, or deploy automatically.

## Android isolation proof: what it does and does not prove

The isolated-process instrumentation probe is useful for measuring:
- distinct OS UID and Process.isIsolated();
- absence of inherited INTERNET permission;
- inability to read the parent app's private file by pathname;
- explicit file-descriptor handoff;
- loopback connectivity behavior;
- whether a fixed diagnostic binary can spawn while retaining the isolated UID.

It does not prove:
- CPU, memory, PID, disk, descriptor, or output quotas;
- reliable process-tree termination or cleanup after force-stop/reboot;
- arbitrary compiler/build tool availability or compatibility;
- safe package installation or dependency caching;
- safe network access to package registries;
- a Termux-to-app workspace broker;
- Redmi Note 13 4G / HyperOS behavior.

A failed or unsupported probe capability is a blocker, not a reason to weaken the acceptance test.

## Platform decision gate

Before implementing a runtime adapter, run a capability matrix on the actual target device and on CI emulator images. The matrix must cover UID separation, file access, descriptor transfer, network denial, process spawn, child/fork behavior, process-tree kill, memory/CPU/PID limits, disk quotas, timeout, cancellation, app force-stop, reboot recovery, and evidence durability.

If Android/Termux cannot enforce a mandatory boundary, keep on-device execution disabled. Evaluate a separately provisioned remote ephemeral sandbox as an explicit alternative; do not silently fall back to host execution. Remote execution must use short-lived scoped credentials, no access to the user's phone or private files, egress allowlists, per-job quotas, and verifiable destruction.

## Required test matrix

| Area | Adversarial test | Pass condition |
|---|---|---|
| Identity | Attempt to read parent app files and sibling mission files | Denied except explicitly transferred read-only inputs |
| Network | DNS, IPv4/IPv6, loopback, Unix sockets, metadata endpoints | Denied by default; only explicitly approved egress succeeds |
| Filesystem | .., absolute paths, symlink swaps, hard links, special files | No read/write outside attempt workspace |
| Secrets | Inspect environment, process args, inherited FDs, common credential paths | No credentials or ambient privileged handles visible |
| Resources | Fork bomb, memory pressure, huge file, noisy output, infinite loop | OS-enforced ceilings; supervisor remains responsive |
| Teardown | Timeout, cancel, app kill, supervisor crash, device reboot | No orphaned workload; attempt state reconciles as terminated or quarantined |
| Recovery | Replay stale attempt ID or revoked mission | Rejected; no stale process resumes |
| Evidence | Forge exit output or skip required test profile | Evaluator refuses success without supervisor-signed execution evidence |
| Regression | Deliberately failing assertion and no-op patch | Mission remains failed/blocked; no false completion |

## Implementation sequence

1. Complete the Android probe and record emulator/device evidence without weakening assertions.
2. Implement a supervisor protocol and attempt state machine with fake-runtime tests only.
3. Implement and independently validate one real isolation backend. Keep the adapter disabled until every mandatory test passes.
4. Add process-tree teardown, crash reconciliation, resource enforcement, and hostile-input tests.
5. Add fixed validation profiles and task-specific evaluator evidence.
6. Connect the self-improvement loop to the runtime behind a feature gate; verify cancellation, restart, retry budgets, and no-op prevention end to end.
7. Enable the runtime only on platforms whose capability matrix is green.

## Current status

The existing workspace can create, inspect, and write bounded files and perform non-executing static website checks. Runtime project validation intentionally returns blocked_sandbox_unavailable. The isolated Android service is a diagnostic probe, not a production execution backend. No claim of autonomous software building should be made until the end-to-end runtime, evaluator, teardown, and recovery tests pass.
