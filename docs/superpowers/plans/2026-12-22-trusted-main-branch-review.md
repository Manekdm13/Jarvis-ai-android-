# Trusted Main-Branch Review Implementation Plan

> **For agentic workers:** Keep the trusted job API-only. Never execute, download, or check out pull-request code or artifacts in the privileged workflow.

**Goal:** Add an independent default-branch static-review status for pull requests targeting `main`.

**Architecture:** A `workflow_run` workflow stored on the default branch calls a Python reviewer from that branch. The reviewer validates canonical GitHub metadata, scans API-provided patches and exact Python Git blobs, then posts `jarvis/trusted-static-review` to the exact PR head SHA.

**Tech Stack:** GitHub Actions, GitHub REST API, Python 3 standard library, existing `jarvis_patch_review.py`.

**Spec:** `docs/superpowers/specs/2026-12-22-trusted-main-branch-review-design.md`

## Global Constraints

- Only current open same-repository PRs whose base branch is `main` can receive a status.
- The workflow must run from the default-branch revision.
- The privileged runner must never check out or execute PR code or download PR artifacts.
- API identity, workflow ID/name, PR head SHA, base repository, and changed-file count must be revalidated.
- API errors, unavailable patches, malformed paths, symlinks, and unavailable Python blobs fail closed.
- The workflow receives only actions read, contents read, pull-requests read, and statuses write.
- No merge, deployment, release, APK signing, or physical-device action is part of this change.

## Review Focus

- A stale upstream run must never mark a newer PR head as reviewed.
- Unexpected workflow IDs or names must not trigger privileged review.
- Symlinks and malformed/unbounded source snapshots must not be treated as regular Python source.
- Missing or truncated diffs must not produce a success status.
- Workflow/reviewer self-modification must not be silently auto-approved.

## Tasks

### Task 1: Build and test API-only review logic
- [x] Validate workflow event, pinned workflow IDs, exact SHA, associated PR, base branch, and canonical PR state.
- [x] Read changed-file patches and exact regular Python Git blobs through the API.
- [x] Enforce canonical paths, source/test pairing, diff rules, bounded base64 UTF-8 source, and AST parsing.
- [x] Add adversarial unit tests and verify they fail before the relevant validation is implemented.

### Task 2: Run trusted review from the default branch
- [x] Trigger after completion of the four existing JARVIS validation workflows.
- [x] Check out only the default-branch SHA.
- [x] Never consume artifacts or execute PR source.
- [x] Grant only the minimal API permissions required.

### Task 3: Integrate tests and document repository administration
- [x] Add trusted-review tests and compile check to existing CI.
- [x] Document required status context and expected source.
- [x] Verify the live `JARVIS main protection` ruleset (ID `30252754`); it currently has no required status checks or approving-review requirement.
- [ ] Review actual PR diff and verify current PR CI.
- [ ] After separate human/admin review and merge of this bootstrap PR, update the existing `main` ruleset to require `jarvis/trusted-static-review` from GitHub Actions alongside the existing CI checks and an appropriate approval policy.
