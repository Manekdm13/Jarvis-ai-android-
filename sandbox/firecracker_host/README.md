# Firecracker host prerequisite probe

This is a **read-only** qualification gate for a future, dedicated, non-production
Linux host. It is deliberately not an executor and cannot start a VM.

## Run

```sh
python3 sandbox/firecracker_host/preflight.py --json
```

The probe checks Linux architecture, root-owned service context, cgroup v2
controllers (CPU, memory, PID and I/O), KVM device, minimum memory and a dedicated mounted staging filesystem with free-space headroom, and
the presence/version of Firecracker, jailer, iproute2 and nftables.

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

**This is not yet a runnable host supervisor.** No production `HostBackend`
exists. In particular, no actual cgroup/network/jailer/Firecracker adapter,
guest init, independent host observer, or receipt signer is wired in. The
preflight remains permanently execution-disabled until those components are
implemented and qualified on a dedicated host.
