# JARVIS Strict Review Policy

## Purpose

JARVIS changes must pass an evidence-based review before project tests begin. A green test suite is not a substitute for reviewing the actual source diff, trust boundaries, and failure behavior.

## Required order

1. **Diff integrity review** — inspect the exact base-to-head diff, changed paths, whitespace, deletions, and unexpected scope.
2. **Static pre-test gate** — run the deterministic strict reviewer. Any blocking finding stops downstream test jobs.
3. **Source review** — inspect security-sensitive changes and cross-language contracts before relying on tests.
4. **Regression validation** — run targeted unit tests, adversarial tests, type checks, integration tests, and emulator tests as applicable.
5. **Release review** — separately verify deployment configuration, signatures, artifact provenance, rollback, and explicit owner authorization.

The CI workflows make the strict review job a prerequisite for their test and build jobs. Feature and fix branches are validated through pull-request events so the gate sees the complete PR diff rather than an isolated push commit.

## Blocking severity

- **Critical:** credential exposure, owner-approval bypass, untrusted code execution outside the qualified sandbox, signature or identity mismatch, unsafe network escape, or fabricated execution/delivery/payment evidence.
- **High:** path traversal or symlink/hardlink races, replay or fencing failures, resource-limit bypass, unsafe deserialization, disabled TLS verification, weakened tests, or missing regression coverage for production changes.
- **Medium:** malformed state transitions, missing recovery/rollback, ambiguous provenance, unbounded operations, or incomplete observability.
- **Low:** maintainability or clarity issues that do not weaken a security or correctness invariant.

Critical and High findings always block. Medium findings block changes to execution, authorization, data integrity, payments, and deployment paths until resolved or explicitly accepted by the owner with a documented scope and expiry. No automatic waiver is permitted.

## Mandatory source-review checklist

For every change that touches mission execution, capability growth, provider integrations, or Android owner approval, reviewers must examine:

- **Identity and authorization:** exact owner, device, mission, task, attempt, signing-key, and approval identities; no model-generated authority.
- **Protocol parity:** Kotlin, TypeScript, Python, D1, and receipt schemas agree on exact required fields, canonical serialization, digest scope, and signature semantics.
- **Snapshot integrity:** exact bytes, canonical relative paths, symlink and hardlink rejection, TOCTOU resistance, immutable manifests, and content digests.
- **Execution isolation:** only an independently qualified Firecracker host may execute untrusted source; no Termux, GitHub-runner, Worker, or ordinary-host fallback.
- **Least privilege:** exact allowed paths, fixed command profile, deny-by-default network policy, bounded CPU/memory/disk/PIDs/time/output, and short-lived credentials.
- **Replay and concurrency:** one-use approvals, fencing tokens, idempotency keys, leases, duplicate-attempt prevention, and race handling.
- **Result provenance:** signed host receipt, independently verified teardown evidence, exact attempt/snapshot binding, and no success inferred from a queue status or host assertion alone.
- **Side effects:** preparation is read-only; execution, marketplace submission, delivery, app installation, payout, and deployment each have their own explicit authorization boundary.
- **Failure handling:** timeouts, partial writes, stale revisions, invalid signatures, host loss, retry policy, quarantine, recovery, and rollback.
- **Evidence:** positive and negative tests cover every new invariant; tests must exercise the real contract rather than echoing expected values from the implementation under test.

## Test policy

- The strict review job is static analysis only; it must not execute application code or project tests.
- Test jobs must depend on the strict review job.
- Production code changes require corresponding regression tests in the same pull request.
- Security-sensitive tests must include adversarial inputs and fail-closed cases, not only happy paths.
- Emulator tests do not prove compatibility with the owner's physical Redmi device.
- Mocked provider tests do not prove live marketplace access, delivery, earnings, or payout.

## Release and owner authority

Passing review and tests does not authorize merging, deploying, signing or installing an APK, contacting a client, submitting marketplace actions, or initiating a payout. Those actions remain separate and require the owner's explicit approval. No capability is considered production-qualified until independent evidence proves its real postconditions.

- Signed APK publication is manual-only: a workflow dispatch from `main` must include `confirm_release=true` and an exact merged, CI-qualified tag. Creating or pushing a `v*` tag alone must never publish a release.
- Planning-only and production Worker deployments are also manual dispatches from `main` with their respective explicit confirmation inputs. A commit-message marker must never trigger a production deployment.

## Required main-branch protection

The static reviewer is not a trusted enforcement boundary if a pull request can replace the reviewer or alter its workflow. Repository administration must protect `main` with a ruleset that requires pull requests and the following GitHub Actions checks before merge:

- `strict-review`
- `worker-typecheck`
- `build`
- `emulator-smoke-test`
- `live-self-improvement-integration`
- `live-browser-run`
- `income-research-validation`
- `firecracker-unit-tests`
- `guest-image-build`
- `firecracker-kvm-vsock-smoke`

Require the independent commit-status context `jarvis/trusted-static-review` in addition to the GitHub Actions checks below; the planning deploy, production deploy, and signed-release workflows also verify this context on the exact source SHA.

The ruleset must apply to administrators and automation identities, prevent bypass, dismiss stale approvals when new commits are pushed, and require the branch to be current with its base before merging. Bind required checks to GitHub Actions as their expected source where the ruleset interface permits it.

The workflow-level release gates independently re-check exact-source CI evidence, but they do not replace protected-branch enforcement. A trusted strict-review implementation should ultimately be maintained on a protected base or supplied by an independently controlled reusable workflow/action; a reviewer executing only the pull request's own mutable code is not a sufficient trust anchor.
