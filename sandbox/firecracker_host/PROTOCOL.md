# Firecracker host protocol v1

This module validates typed workspace manifests and execution receipts before a
trusted supervisor or Android control plane accepts staged inputs or completion
evidence. It performs no filesystem writes, archive extraction, VM launch, or
network calls.

## Workspace manifest

The manifest binds an attempt ID, specialist task ID, persisted approval-scope
digest, one-time fencing token, and a canonical SHA-256 digest over a bounded
list of regular files. Paths must be relative POSIX paths, remain under explicit
approved prefixes, avoid protected credential locations, and be unique even
under case folding. Each entry declares an exact byte size, SHA-256, and a
restricted mode. Limits are 2,000 files, 8 MiB per file, and 128 MiB total.

A future staging implementation must independently open files without following
symlinks, verify the actual bytes against each digest, reject hardlinks and
special files, and write only into a newly-created private attempt directory.
This manifest validator alone is not a safe extractor.

## Execution receipt

A receipt binds attempt/task, approval scope, workspace digest, fencing token,
sandbox identity, output digest and size, bounded runtime, required in-guest
checks, deny-all network policy, secret-exposure status, and independent teardown
evidence. A receipt is rejected unless a caller supplies a real asymmetric
signature verifier using a pinned supervisor public key. The verifier receives
canonical JSON bytes with only the detached signature omitted.

Success requires all required checks, zero exit, a verified signature, a
deny-all network claim, no secret exposure, and independent confirmation that
the VM is destroyed, its cgroup is empty, and no process remains. Unknown or
failed teardown must be quarantined by the existing attempt state machine.

## What this does not do

There is no Firecracker host, jailer invocation, cgroup controller, TAP/network
namespace setup, guest init, signed receipt producer, or VM teardown observer in
this commit. No code execution is enabled. The next integration must supply
those OS-enforced controls and adversarially prove them on a dedicated host.
