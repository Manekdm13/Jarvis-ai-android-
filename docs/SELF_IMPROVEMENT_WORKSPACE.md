# JARVIS self-improvement workspace adapter

The Termux agent exposes the `self_improvement_workspace` device-task action. It delegates to `scripts/jarvis_self_improvement_workspace.py`.

## Required mission envelope

Every operation requires a persisted, explicitly approved mission represented in the authenticated device-task payload:

- `id`: stable mission ID, 1–64 safe characters.
- `approved_by_user`: must be `true`.
- `created_at_ms` and `expires_at_ms`: valid, unexpired approval window.
- `allowed_paths`: one or more repository-relative path prefixes.
- `max_changed_files`: bounded to 1–500.
- `max_build_minutes`: bounded to 1–240.

The Android mission store and action-approval ledger remain the authority for creating this envelope. A device task must only be enqueued after that approval has been checked; a JSON boolean supplied by an untrusted chat message is not a substitute for the Android approval flow.

## Operations

1. `inspect`: verifies the primary checkout is clean and the base SHA exists, then creates a fresh Git worktree and mission branch outside the primary checkout.
2. `apply`: parses a patch, checks its paths against the mission allowlist and credential exclusions, enforces the file budget, runs `git apply --check`, and applies only inside the isolated worktree. Patch payloads are limited to 6 KiB to fit the current D1 device queue transport. Both the durable specialist executor and the autonomous repair path require a production-source change plus a recognized automated-test-file change before validation can run; source-only and documentation-only patches cannot complete a mission.
3. `validate`: validation groups are selected from the changed source paths. Python-only engine changes request the fixed `python_tests` profile. Worker changes additionally require `worker_tests`; Android app/build changes additionally require Android unit/build checks. The dedicated Firecracker guest currently exposes only the fixed `python-tests` profile. Until qualified Worker and Android guest profiles are added, those changes are explicitly blocked rather than silently treated as Python-tested. The Termux process never falls back to running model-generated source or dependency code locally. The test-only local-execution override is available only to controlled unit-test fixtures. A configured supervisor adapter must return revision-bound results only after the signed receipt and independent teardown attestation have been verified.

## Deliberate exclusions

The adapter has no merge, push, release, deployment, production-write, or approval-grant operation. A successful validation returns evidence for human review; it does not authorize merging. Workspaces are not silently reused: a duplicate mission workspace is rejected rather than overwritten.
