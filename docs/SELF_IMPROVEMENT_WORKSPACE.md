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
3. `validate`: always runs the fixed `python_tests` and `worker_tests` groups. `python_tests` executes the repository's `tests/test_*.py` suite with the active Termux Python interpreter. Worker dependencies are installed from the declared package manifest only when missing or changed, with lifecycle scripts disabled. Android unit/build checks are added only when the patch changes Android app/build/workflow paths. If those paths change without a configured Android SDK, validation blocks and the task cannot be marked complete; non-Android specialist work is not blocked by an unavailable Android toolchain. All checks are fixed allowlisted commands bounded by the mission time budget.

## Deliberate exclusions

The adapter has no merge, push, release, deployment, production-write, or approval-grant operation. A successful validation returns evidence for human review; it does not authorize merging. Workspaces are not silently reused: a duplicate mission workspace is rejected rather than overwritten.
