## Objective and scope
Describe the user-visible outcome and the exact boundaries of this change.

## Acceptance criteria (written before implementation)
- [ ] Each criterion is observable and testable.
- [ ] Required behavior and failure behavior are both specified.
- [ ] Security, privacy, cost, and recovery invariants are included where relevant.

## Evidence baseline
- Base commit:
- Head commit:
- Related PRs / dependencies:
- Relevant CI run IDs:
- Device / Android API levels tested:

## Findings and corrections
For every confirmed defect, include:
| ID / Severity | Exact path + symbol/line | Reproduction + impact | Regression test | Fix commit | Verification |
|---|---|---|---|---|---|
| | | | | | |

List unverified risks separately. Do not label an unverified risk as a confirmed defect or fixed issue.

## Mandatory review checklist
- [ ] Full diff reviewed; no unrelated changes, secrets, credentials, or private data.
- [ ] Dependencies, versions, licenses, native artifacts, and supply-chain provenance reviewed.
- [ ] Trust boundaries and data flows reviewed.
- [ ] Authentication, authorization, approval scope, replay, idempotency, and expiry reviewed where relevant.
- [ ] Offline-only behavior checked at every JARVIS-owned network entry point.
- [ ] Input/output bounds, timeouts, cancellation, concurrency, and resource limits tested.
- [ ] Failure recovery, process death, reboot, retries, and cleanup tested.
- [ ] Privacy, logging, redaction, and data retention reviewed.
- [ ] Tests verify invariants rather than implementation-specific wording.
- [ ] CI passed on the exact final head SHA; links and run IDs supplied.
- [ ] Physical-device qualification is distinguished from emulator evidence.
- [ ] No Critical or High findings remain; Medium findings have documented resolution or owner acceptance.

## Test evidence
List exact commands, test names, workflow URLs/run IDs, and outcomes. Do not report tests that were not run.

## Release and authorization boundaries
- [ ] This PR does not merge, deploy, release, access production data/traffic, activate paid services, or install an APK unless separately authorized.
- [ ] Any required owner approval is identified explicitly.

## Residual risks and next gate
List what remains unproven, its severity, owner, and the evidence needed to close it.
