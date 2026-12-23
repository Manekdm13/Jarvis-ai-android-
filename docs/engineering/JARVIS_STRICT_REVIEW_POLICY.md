# JARVIS Strict Review Policy

## Purpose

JARVIS changes must pass evidence-based review before project tests begin. A green test suite is not a substitute for reviewing the actual source diff, trust boundaries, and failure behavior.

## Required order

1. Diff integrity review — inspect exact base-to-head diff, changed paths, whitespace, deletions, and unexpected scope.
2. Static pre-test gate — run deterministic strict review; blocking findings stop downstream test jobs.
3. Source review — inspect security-sensitive changes and cross-language contracts.
4. Regression validation — run targeted tests, adversarial tests, type checks, integration tests, and emulator tests as applicable.
5. Release review — separately verify deployment config, signatures, artifact provenance, rollback, and explicit owner authorization.

## Mandatory source-review checklist

For mission execution, capability growth, provider integrations, and Android owner approval, review exact identities and authorizations; Kotlin/TypeScript/Python/D1/receipt protocol parity; snapshot hashes and symlink/hardlink/TOCTOU resistance; qualified Firecracker-only execution; least privilege and resource bounds; replay/fencing/idempotency; signed result provenance; explicit side-effect approvals; recovery/rollback; and positive/negative tests of real contracts.

## Test policy

The Android, Income, direct-provider, and Firecracker workflows each enforce a separate `strict-review` job before their validation jobs; downstream jobs declare it as a dependency. The job reviews exact base/head snapshots without running project code. It fails closed on malformed or unavailable commits, empty diffs, more than 300 changed files, diffs above 4 MiB, symlinks/submodules, executable-mode changes, binary/LFS changes, unsafe added lines, and whitespace errors. It is a preliminary deterministic gate, not a replacement for the default-branch trusted reviewer or human/admin review. The optional credentialed staging-gateway smoke is restricted to pushes on `main`; it is not exposed to pull-request or feature-branch workflows.

- Static review must not execute application code or project tests.
- Test jobs must depend on strict review.
- Production changes require regression tests in the same PR.
- Security-sensitive tests include adversarial and fail-closed cases.
- Emulator tests do not prove compatibility with the owner's physical Redmi device.
- Mocked providers do not prove live marketplace access, delivery, earnings, or payout.

## Release and owner authority

Passing review and tests does not authorize merging, deploying, signing/installing APKs, contacting clients, marketplace submissions, capability promotion, or initiating payouts. Each consequential action requires the owner's explicit approval. No capability is production-qualified without independent evidence of its real postconditions.

## Required main-branch protection

The repository already has an active ruleset named `JARVIS main protection` (ID `30252754`) targeting `refs/heads/main`. Its currently verified rules enforce pull requests, deletion protection, and non-fast-forward protection. It currently requires zero approving reviews and has no required CI/status checks. Do not create a duplicate ruleset.

After the trusted-review bootstrap has received separate human/admin review and is merged, repository administration must update this existing ruleset to require PRs, the following checks, and an appropriate approval policy:

- `JARVIS Android strict-review`
- `JARVIS Income strict-review`
- `JARVIS Provider strict-review`
- `JARVIS Firecracker strict-review`
- `worker-typecheck`
- `build`
- `emulator-smoke-test`
- `live-self-improvement-integration`
- `live-browser-run`
- `income-research-validation`
- `worker-validation` (direct-provider routing)
- `firecracker-unit-tests`
- `guest-image-build`
- `firecracker-kvm-vsock-smoke`
- `jarvis/trusted-static-review` (commit status; expected source: GitHub Actions)

Apply the ruleset to admins and automation identities, prevent bypass, dismiss stale approvals, and require the branch to be current with base. Bind expected status source to GitHub Actions where supported.

The independent reviewer runs only from the default-branch workflow revision. For each changed-file patch, it cross-checks the number of added and removed lines against GitHub's canonical file metadata and fails closed on a mismatch, including a truncated patch. It reads canonical GitHub metadata, patches, and exact Python Git blobs via API. It never checks out, downloads, imports, or executes PR code or artifacts. Fork PRs are intentionally not status-eligible until a separately safe cross-repository status contract is designed. Changes to any workflow or trusted reviewer code fail the status and require separate human/admin control.

The bootstrap PR cannot attest to itself because the workflow does not exist on the default branch until merged. It requires separate human/admin review. The trusted status remains unenforced until repository administration updates the existing `main` ruleset to require `jarvis/trusted-static-review` from GitHub Actions.
