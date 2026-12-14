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
2. `apply`: parses a patch, checks its paths against the mission allowlist and credential exclusions, enforces the file budget, runs `git apply --check`, and applies only inside the isolated worktree. Patch payloads are limited to 6 KiB to fit the current D1 device queue transport.
3. `validate`: runs only the fixed `python_tests`, `worker_tests`, `android_unit`, and `android_build` check groups, bounded by the mission time budget. `python_tests` executes the repository's `tests/test_*.py` suite with the active Termux Python interpreter; Worker tests/typecheck and Android unit/build checks remain separate.

## Deliberate exclusions

The adapter has no merge, push, release, deployment, production-write, or approval-grant operation. A successful validation returns evidence for human review; it does not authorize merging. Workspaces are not silently reused: a duplicate mission workspace is rejected rather than overwritten.
