# JARVIS Production-Readiness Review System

## Authority and non-negotiable boundaries

This is the mandatory review gate for the Android app, embedded Python, local inference, gateway Worker, and connected execution services. Green CI is necessary but never sufficient.

The owner retains authority over merges, deployments, releases, production traffic/data access, paid-service activation, and installation on a personal device. Reviewers and automation may inspect, test, and prepare changes; they must not cross those boundaries.

## Continuous review loop

1. Freeze the evidence baseline: repository, PR, exact base/head SHAs, branch ancestry, changed paths, dependency versions, CI run/job IDs, and review threads.
2. Map requirements to implementation: trust boundaries, data flows, permissions, network entry points, persistence, external dependencies, and failure/recovery paths.
3. Find and reproduce defects. Record exact file, symbol/line, trigger, impact, proof, and a minimal reproduction. Separate confirmed defects from unverified risks.
4. Define acceptance criteria and regression tests before editing.
5. Fix root causes with the smallest complete correction. Never weaken validation, remove coverage, or change expected behavior merely to make CI green.
6. Verify in increasing scope: targeted tests, regression tests, Android instrumentation/emulator, Worker tests/type checks/migrations, dependency/security checks, and integration tests.
7. Independently re-review the resulting diff for bypasses, regressions, concurrency, privacy, unsafe defaults, resource exhaustion, and cleanup.
8. Repeat until no release-blocking findings remain. Explicitly record anything unproven.

## Severity and release policy

- Critical: exploitable security boundary failure, unauthorized consequential action, credential exposure, data corruption/loss, or unsafe production side effect. Stop progression.
- High: major reliability/function failure, Offline-only escape, approval/lease bypass, unsafe model/update installation, or unbounded resource consumption. Stop release progression.
- Medium: material degraded behavior, incomplete recovery, significant compatibility/performance issue, or missing meaningful regression coverage. Fix or obtain documented owner acceptance and mitigation before release.
- Low: limited impact or maintainability issue. Track and schedule; release only if required acceptance criteria remain satisfied.
- Informational/unverified risk: not a confirmed defect. Assign an evidence-gathering action; never report it as fixed or proven safe.

No unresolved Critical or High finding may remain at a release candidate. Medium findings may not be silently waived.

## Mandatory acceptance gates

### Repository and change integrity
- Verify exact PR head/base SHAs and branch ancestry; inspect the complete diff.
- Confirm no secrets, credentials, personal data, debug bypasses, or unrelated changes entered the patch.
- Keep PRs draft until their evidence and review are complete.
- Review dependency additions, plugin versions, transitive dependencies, licenses, native binaries, and supply-chain provenance.

### Android and Kotlin authority
- Kotlin remains sole authority for Android APIs, permissions, Accessibility, notifications, Keystore, task persistence, owner approvals, and consequential actions.
- No model or Python tool may self-authorize an action, change permissions, or bypass fresh scoped approval.
- Validate lifecycle, background restrictions, process death, reboot, concurrency, cancellation, timeouts, and cleanup.
- Emulator success is not physical-device qualification.

### Embedded Python
- Only a fixed operation registry and versioned, size-bounded JSON contract are allowed.
- Reject unknown operations, malformed schemas, oversized input/output, invalid IDs, and main-thread execution.
- No arbitrary eval/exec, dynamic imports, subprocess, filesystem access, or network access.
- Bound AST complexity, numeric magnitude, exponentiation, recursion, execution time, and output size.
- Test adversarial inputs, exceptions, repeated calls, cancellation, interpreter initialization, and process recreation.

### Offline-only network boundary
- Missing, unreadable, or unknown persisted mode must fail safely; corruption must never re-enable network access.
- Audit every JARVIS-owned network entry point: gateway, health checks, browser/research, cloud TTS, pairing, remote missions/actions, updates, background workers, telemetry, and retries.
- Offline-only must reject before opening a socket or scheduling work. The explicitly owner-started model download is the only documented setup exception.
- Cancel JARVIS-managed work when entering Offline-only; clear one-time approvals and leases; prove tasks do not auto-resume when networking is re-enabled.
- Other apps and websites remain outside JARVIS's network boundary.

### Model supply chain and local inference
- Pin artifact repository, immutable revision, exact byte count, and SHA-256; verify before atomic installation and before first inference.
- Test redirects, Range resume, ignored/malformed ranges, 200/206/416 responses, short/long bodies, cancellation, low storage, corruption, stale partials, and interrupted installation.
- Check available memory before backend initialization and CPU fallback; do not count virtual memory extension as physical RAM.
- Bound context, prompt, reasoning, output, concurrency, and inference time; recover from GPU/native failures without leaking engines.
- Validate runtime compatibility against the exact pinned model artifact.
- Physical Redmi qualification must measure actual backend, cold/warm latency, PSS/peak memory, low-memory state, thermals, battery, crashes, and sustained use.

### Gateway and external services
- Keep provider credentials server-side; never put keys in APK, preferences, source, logs, prompts, or test artifacts.
- Validate provider/model identifiers against current official documentation and the configured account's access.
- Paid providers must be opt-in, cost-bounded, observable, and disabled until the owner configures credentials and explicitly approves activation.
- Enforce authentication, replay protection, rate limits, bounded payloads/responses, timeouts, SSRF controls, and fail-closed authorization.
- Validate every database migration against a fresh database and a representative prior schema; prove data preservation and recovery.

### Release and operations
- CI must pass on the exact candidate SHA; rerun after any source or workflow change.
- Verify APK package identity, version, signing identity, permissions, ABI contents, dependency inventory, and provenance.
- Verify crash reporting, redaction, logs, storage growth, model deletion/recovery, and safe update behavior.
- Keep staging isolated from production. No production traffic/data, deployment, release, merge, spending, or device installation without separate owner authorization.

## Required finding record

Every confirmed finding must record:
- Stable ID and severity.
- Exact repository path, symbol, and line/diff hunk.
- Reproducible trigger and steps.
- User/security/privacy/reliability/cost impact.
- Proof: failing test, CI log, trace, or authoritative source.
- Acceptance test that fails before the fix and passes after.
- Correction commit SHA and root-cause explanation.
- Exact verification commands/workflow IDs and outcomes.
- Residual risk and the evidence still required.

## Evidence ledger for the current Android foundation

| Area | Required evidence |
|---|---|
| PR #376 embedded Python | Chaquopy build on supported host, Python 3.13 on Android, bridge contract/adversarial tests, ARM64 APK inspection, lifecycle and memory tests |
| PR #377 LiteRT-LM | Exact model verification, runtime/API compatibility, backend fallback tests, Offline-only tests, emulator instrumentation, physical Redmi qualification |
| Stacked integration | End-to-end chat routing, local tools, online fallback, Offline-only isolation, approval lifecycle, process-death/reboot recovery |
| Gateway | Current provider model validation, secret isolation, cost controls, auth/replay/abuse tests, migration safety, isolated staging evidence |
| Release candidate | Full green CI on candidate SHA, zero Critical/High findings, Medium findings resolved or owner-accepted, package/signing/permissions review, device acceptance |

## Current known state when this gate was introduced

- PR #376 is an open draft; recorded head 22f99fe9ed76bf5f0389bbb9c837355e546c002e.
- PR #377 is an open draft stacked on PR #376. The corrective runtime/test commit was 55c0447160f9d08a344ba58bd9c5f1005c9ae879; the review-system document and PR-template commits followed as 91cbd5745dff482c9a0bcff1489b58054ab84c6d and 8df9612144076f6740e4082472bfc3f6b335c396. The review-system commits were followed by Python numeric-boundary regression coverage in commits b8efa30be43002810a8aea8681fe8dfe7781adc7 and d7bc1263ca3cd1090c733f5a6322f89a31a8f92a (the latter corrects the test assertion). The latest observed PR head at this update is d7bc1263ca3cd1090c733f5a6322f89a31a8f92a.
- The earlier PR #377 instrumentation failure was an assertion expecting obsolete pause text. The implementation clears one-time approval and execution lease; the assertion was aligned to that security invariant in commit 55c0447160f9d08a344ba58bd9c5f1005c9ae879.
- The corrective commit's Android build/emulator and Firecracker workflows were observed in progress; Worker validation passed. New CI runs for the review-system commits were also observed in progress. The latest observed CI is not a complete green result on a fully qualified release candidate.
- A low-severity coverage gap was found in the embedded Python calculator tests: boolean literals, non-finite float literals, out-of-range numeric literals, and bounded negative exponents lacked explicit regression cases. Added those cases; the runtime already rejects unsafe values, so this is a coverage correction rather than a runtime behavior change. The exact-head CI result is pending.
- CI workflow #6105 Android build job 160543910399 failed during Gradle plugin resolution after repeated HTTP 429 responses from Maven Central for Kotlin and Chaquopy plugin marker artifacts; no Kotlin compilation was reached. Corrected plugin repository priority in settings.gradle.kts (Gradle Plugin Portal first) in commit a9075682606e5745d857abaa0e13eedb9bd1e50f. This is a mitigation for plugin-marker resolution, not proof that Maven Central dependency rate limits are eliminated; a fresh build must verify it.
- Physical Redmi Note 13 4G qualification has not been completed. Do not infer GPU compatibility, speed, thermals, battery behavior, or sustained stability from emulator tests.
- OpenAI model IDs gpt-6.2-sol and gpt-6.3-astra were checked against current official OpenAI API documentation on 2026-12-26. This confirms the names exist in current documentation, not that the owner's API project has access or that any paid provider is configured or approved.


## Latest audit findings and corrections (2026-12-26)

### F-ANDROID-UPDATER-001 — High — updater download could outlive Offline-only after process death

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/AppUpdater.kt`, `downloadAndInstall()` and `cancelPending()`.
- **Trigger:** Android's `DownloadManager.enqueue()` accepted an APK transfer, then the app process died before the numeric download ID was committed to `jarvis_update_downloads/active_download_ids`.
- **Impact:** the OS-owned transfer could continue without an ID in JARVIS's cancellation ledger. A later Offline-only transition could not reliably discover or cancel it. This violated the intended JARVIS-owned network boundary.
- **Root cause:** the original ordering persisted the DownloadManager ID only after enqueue, leaving an untracked crash window.
- **Correction:** commit a unique recovery token before enqueue; include that token in the app-owned DownloadManager title; serialize the Offline-only mode check, token persistence, enqueue and ID persistence under the same lock. If the process dies before ID persistence, Offline-only recovery queries JARVIS's DownloadManager rows by token and recovers the numeric ID. Query failures preserve tokens for retry rather than discarding recovery evidence.
- **Correction commits:** `554354446cfefa4bc059173241cc81d1afffebe8` introduced the token ledger and recovery query; `79bdef789bc49af5998332188f8f06ad9ae35967` serialized enqueue against Offline-only cancellation; `d754748dfde8aad4f2ffe94a6a7b1b9ba4b2bbbd` added Android instrumentation regression coverage.
- **Acceptance test:** `JarvisOfflineNetworkBoundaryTest.offlineCancellationRecoversAnEnqueuedDownloadFromItsPreEnqueueToken` simulates process death after token persistence and proves that Offline-only cancellation recovers and cancels the otherwise-unrecorded ID. This test has been added but has not yet passed on CI at this checkpoint.
- **Residual risk:** Android DownloadManager query/title behavior and process-death handling still require emulator instrumentation; physical Redmi validation remains separate. No claim of verified fix until exact-head CI completes.

### Latest evidence snapshot

- PR #376 remains open/draft at `22f99fe9ed76bf5f0389bbb9c837355e546c002e`; Android workflow run 6086 completed successfully on that exact commit.
- PR #377 remains open/draft and stacked on PR #376. The latest source/test commits above require fresh CI on the updated head.
- PR #377 Android workflow run 6124 is the pull-request-triggered validation for the current head `8ee4a1a1071cfab64728c3a3ac2a02341fb088dc`; its build, emulator, Worker type-check and live integration jobs were queued at the latest poll. A duplicate push-triggered Android run 6123 was also queued. Do not treat queued jobs as passed or failed.
- Earlier Android run 6113 (before the updater correction) has passed Worker type-check, live self-improvement integration and Android build; the emulator smoke test is still in progress. This demonstrates the Gradle Plugin Portal priority mitigation allowed the build to reach and complete APK compilation, but it does not validate the updater correction or the latest head.
- Income-research Worker validation run 1800 is in progress. Firecracker qualification run 1692 is pending and exposes no job records at the latest poll.
- The new updater crash-recovery instrumentation test is awaiting exact-head CI. The model manager, provider, gateway and remaining Offline-only network entry points remain under review; no additional confirmed defect is asserted in this snapshot.
- Physical Redmi Note 13 4G qualification, full Offline-only radio-off testing, native GPU/CPU qualification, sustained thermal/battery testing, and production gateway/staging evidence remain open gates.


- **Newest source head:** `d2f4bdaf936f5694990e374b2726eb4f38edacef` removes a redundant updater recovery helper after the crash-recovery implementation. Push-triggered Android workflow 6127 (run `51926724414`) is queued for this code head; Worker validation run 1803 is pending. Earlier pull-request run 6124 on the prior equivalent source state remained queued at last poll. The updater regression test is not yet verified.



## Follow-up audit: atomic Offline-only admission and model readiness (2026-12-26)

### F-ANDROID-OFFLINE-RACE-001 — High — updater admission was not atomic with Offline-only mode changes

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/JarvisAiModePreferences.kt` (`save()`, `withNetworkAllowed()`) and `app/src/main/java/com/manekdm13/jarvis/AppUpdater.kt` (`downloadAndInstall()`).
- **Trigger:** the updater could pass its policy check while another thread saved Offline-only mode, because the mode preference write and DownloadManager enqueue used different synchronization.
- **Impact:** a new OS-managed updater transfer could be enqueued concurrently with an Offline-only switch, even though the durable token/ID ledger allowed later cancellation.
- **Correction:** mode writes and short request-admission critical sections now share `MODE_LOCK`. Updater token persistence, enqueue and ID persistence execute inside `withNetworkAllowed`, so either the updater admission completes before Offline-only commits (and the subsequent cancellation sees its durable record), or the mode change commits first and admission is rejected. The critical section is deliberately limited to admission/enqueue, not long-running network I/O.
- **Correction commits:** `fa47a0a4d8b3fff905c9114c88f427fc8447b9ff` and `6de8bba27d46cb80383f0f884a67084b87d599a1`.
- **Acceptance test:** `JarvisOfflineNetworkBoundaryTest.offlineModeSwitchWaitsForAnAdmittedUpdaterStartToFinish` verifies the mode write blocks while admission is open and later admissions are rejected. Added in `f74cb2208498735bbc468b3a28211c9233ea70aa`; awaiting CI.

### F-ANDROID-MODEL-READY-001 — Medium — an installed model could be advertised READY before its pinned hash was checked

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/JarvisLocalModelPolicy.kt`, `effectiveStatus()`; provider startup initializes an installed file as READY while `modelIntegrityVerified` starts false.
- **Trigger:** app process restarts with a same-sized model artifact in app-private storage; size-only presence was enough for the READY branch even though the SHA-256 check had not run in this process.
- **Impact:** UI/router state could advertise the model as ready before integrity verification. The inference path already called `verifyInstalled()` before loading, so this was a readiness-truth defect, not evidence that corrupt model bytes were executed.
- **Correction:** the initial process status is now `VERIFICATION_REQUIRED`, not `READY` or `FAILED`. Auto fallback and Offline-only routing may enter the provider in this state only so `generate()` can run the full pinned SHA-256 check; LiteRT-LM engine initialization and token generation remain after that check. A mismatch transitions to `FAILED`. Explicit model repair clears the process-local verification flag before touching the installed artifact.
- **Correction commits:** current follow-up is included in PR #377 exact-head source at `da9c868f9fe9a181c488e6501abc358a1fb6de80`; regression coverage in `AiRouterTest` and `JarvisLocalModelPolicyTest` covers Auto/Offline-only entry, unverified status, missing model and verified recovery.
- **Acceptance tests:** `autoFallsBackToInstalledModelAwaitingFirstUseIntegrityVerification`, `offlineOnlyAllowsProviderToVerifyPreviouslyInstalledModelBeforeFirstTurn`, `installedModelRequiresVerificationAfterProcessRestart`, `verificationRequiredModelCanEnterProviderButNeverCountsAsVerifiedReady`, and `missingModelIsNeverReportedAsVerificationReady`. Exact-head CI is running; no Android pass is claimed yet.

### Latest follow-up evidence

- Current PR #377 source/test head: `6a72e78b58f7173e8bc09e2dc596b0abaf541927`; stacked base remains PR #376 head `22f99fe9ed76bf5f0389bbb9c837355e546c002e`. Both PRs remain open drafts.
- The updater process-death recovery test, atomic Offline-only admission test, and model readiness tests are present at this head but have not yet been verified by CI.
- Prior Android run 6113 passed the Android build, Worker type-check and live integration; emulator smoke testing was still in progress at the last reliable poll. Run 6127 (for the previous updater-only head) was queued. Those results do not qualify this latest head.
- No physical Redmi qualification, radio-off network boundary test, full gateway staging qualification, or Firecracker qualification is claimed.



### F-ANDROID-LLM-STREAM-001 — Medium — context-window truncation could be returned as a complete answer

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/LiteRtLocalAiProvider.kt`, `runConversation()`.
- **Trigger:** LiteRT-LM terminates a stream with `finishReason="max_tokens"` when the engine context window is filled and the response is cut off. The previous collector appended text and returned it without examining the terminal marker.
- **Impact:** a partial response could be presented as a complete answer, creating misleading/incomplete instructions or analysis.
- **Evidence:** pinned LiteRT-LM v0.21.0 `Message.kt` documents `finishReason`; `max_tokens` specifically means the context window cut off the response. The terminal stream message carries the finish reason. `Message.toString()` returns primary contents, while auxiliary channels such as `thought` are exposed separately through `Message.channels`.
- **Correction:** collect the terminal finish reason; reject missing completion markers and `max_tokens` truncation. Preserve the existing primary-content-only rendering so the auxiliary thought channel is not included in the visible answer.
- **Correction commits:** `662f4d116a68c451c8d4fec56e65663c0b560c7e` and `a916be73bda24b127410b8bbafb82996b7c004fe`; regression tests in `e8c551faed05b799f2fb6e0ebb4cf61ca6113de6`.
- **Correction:** JARVIS now enables `ExperimentalFlags.enableBenchmark` only around `Engine.initialize()`, restores the previous process-global value in `finally`, and serializes all JARVIS LiteRT-LM engine work on its single inference dispatcher. Once the terminal callback arrives, it reads `Conversation.getBenchmarkInfo().lastDecodeTokenCount` before closing the Conversation. The policy rejects a missing finish reason, context-window `max_tokens`, zero decoded tokens, and any terminal reason that reaches the full 384-token output budget; it conservatively treats a full budget as possibly truncated.
- **Correction commits:** `f3faa66b539a07cfe2f46d743acb4ead6a1a95fe`, `1f340c4b96e216dfb836e2b3bcfe1cfdb6bc182b`, `c368d5ff3d3f8ffc32ac2c985f9d5012e8c96616`, `0aaf5cbec867cbb692055b8d7cc25a8e6b2b00bc`.
- **Regression coverage:** JVM tests cover natural stop below budget, unknown terminal reason below budget, stop at budget, unknown reason at budget, zero count, invalid budget, missing finish marker and context-window truncation. The model-installed Android frame probe also checks a positive decode count and logs it with backend, frame gap and inference time.
- **Residual risk:** the benchmark flag is experimental and process-global. JARVIS scopes it to initialization and serializes its own engine creation, but physical Redmi measurements must still verify counter semantics and benchmark overhead on both GPU and CPU. The Android probe skips when the verified model is not installed. Exact-head CI and physical-device qualification remain mandatory.

### Latest exact-head state — 2026-12-26

- PR #377 is open and draft, targeting `main`, at exact head `1f2f33b67eb0fd0b078268ec285a0c8cc2f76356`. PR #376 (`22f99fe9ed76bf5f0389bbb9c837355e546c002e`) is closed and merged.
- The current PR includes the pinned-model downloader URL restriction, Offline-only exception tests, model integrity readiness tests, LiteRT-LM stream lifecycle tests, GPU frame probe, and updated upstream research/production review. The exception now connects only to the exact immutable Hugging Face model path; an alternate host is rejected before connection.
- Exact-head GitHub Actions at this snapshot: Android run `51959551708` pending; Firecracker run `51959551652` pending; Income Worker run `51959551662` queued. No exact-head pass is claimed and no combined status checks have been reported yet.
- Earlier Firecracker run `51958196452` completed all three jobs successfully on older commit `cffdd5556c32b8442ecd50c068bda03e43d66fc7`; it is not evidence for the current exact head.
- Physical Redmi Note 13 4G inference, Adreno frame pacing, thermal/battery behavior, speech-language-pack support and HyperOS lifecycle are not yet qualified.
- No merge, deployment, release, paid activation, production access or device installation was performed.



- **Final re-review correction before CI:** the first readiness-policy edit grouped `FAILED` and `READY` states, which would have changed the established no-model failure state to `NOT_DOWNLOADED`. The branch was separated again so a verified model can recover to READY, an installed-but-unverified model remains FAILED, and an existing FAILED state without an installed model remains FAILED. Correction commit: `68ad0abc1f2cec7c09e7cef63e8022cbcba6b131`. Existing regression test `failedStatusIsPreservedWhenNoModelIsInstalled` covers this invariant. This was caught by source/test cross-review before claiming CI success.
- **Latest code head:** `68ad0abc1f2cec7c09e7cef63e8022cbcba6b131`. The latest available Android workflow 6141 was queued for the earlier head `02e29454ed0783c7a6c3466dbe3dccab9de9da97`; it does not validate this latest code. A fresh exact-head build, JVM tests and emulator suite remain mandatory.


### F-ANDROID-UPDATER-SUPPLY-001 — Medium — release metadata could select a noncanonical APK URL or unsafe version filename

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/AppUpdater.kt`, `check()` and `downloadAndInstall()`.
- **Trigger:** the updater previously trusted the `browser_download_url` field from release metadata if it ended in `.apk`, and interpolated the release tag into a DownloadManager destination filename without a strict character allowlist.
- **Impact:** compromised or malformed release metadata could direct the installer flow to an APK outside the canonical repository release path; unsafe tag characters could also affect the generated download filename.
- **Correction:** validate HTTPS URL scheme, exact `github.com` host, no credentials/query/fragment, exact owner/repository release-download path, a single tag segment and an APK filename. Validate version tags against a bounded filename-safe character allowlist both when reading release metadata and immediately before download.
- **Correction commits:** `92ff4575d82fd4484c283022ce05dde35f106c2a`; regression coverage in `164393e4d67794c9a896be87c49ffbe9c28f0329` and assertion correction in `6227b56d9b88804ace4e59db5018d9ea1c9a7915`.
- **Acceptance tests:** `AppUpdaterPolicyTest.acceptsOnlyOfficialHttpsReleaseApkAssets` and `updateVersionCannotEscapeItsPrivateDownloadFilename`. Added; awaiting CI.
- **Residual risk:** Android package signature verification and user-confirmed system installer UI remain required; URL validation does not replace signing-key integrity or release provenance.

### Latest source snapshot

- PR #377 source/test head: `6227b56d9b88804ace4e59db5018d9ea1c9a7915`; review ledger update follows separately. PR #377 remains open/draft and stacked on PR #376 head `22f99fe9ed76bf5f0389bbb9c837355e546c002e`.
- All newly added regression tests (updater crash recovery, atomic Offline-only admission, model readiness/integrity, truncated model stream, updater release URL/version validation) remain pending exact-head CI. No success is claimed.
- Android workflow 6141 was queued against source commit `02e29454ed0783c7a6c3466dbe3dccab9de9da97`, not the latest code. No completed exact-head build/test/emulator evidence is currently available.


## Definition of production-ready

JARVIS is production-ready only when every mandatory gate has recorded evidence on the exact release candidate, Critical and High findings are zero, Medium findings are resolved or explicitly accepted by the owner, recovery and security invariants are independently tested, and the target Redmi device passes physical qualification. CI green, an installable APK, or a successful demo alone never satisfies this definition.


### F-OFFLINE-NETWORK-ADMISSION-002 — High — gateway and paired-device requests had a mode-switch admission race

- **Exact locations:** `app/src/main/java/com/manekdm13/jarvis/AiGatewayClient.kt`; `app/src/main/java/com/manekdm13/jarvis/JarvisDevicePairingClient.kt`; `JarvisAiModePreferences.withNetworkAllowed()`.
- **Trigger:** the clients checked Offline-only before constructing a connection, then started the socket later at `responseCode` or `outputStream`. A concurrent mode switch could commit between the check and the first network operation, allowing a request to start after Offline-only was saved.
- **Impact:** the prior check alone did not enforce the documented no-new-request-after-mode-change guarantee for gateway chat/research/TTS/mission actions and paired-device requests.
- **Correction:** serialize each first socket operation with mode changes using the shared `withNetworkAllowed` lock. The lock covers only request admission/body start, not response waiting or long-running I/O. Applied to all gateway HTTP paths and pairing, dispatch, readiness, status and reconciliation paths.
- **Regression coverage:** renamed and generalized `offlineModeSwitchWaitsForAnAdmittedGatewayNetworkStartToFinish` in `JarvisOfflineNetworkBoundaryTest`; it verifies an admitted request start finishes before Offline-only commits and all later admissions are rejected. Existing API boundary tests verify Offline-only rejects every entry point before socket creation.
- **Correction commits:** `ea11bbb7626042254511149a487a8e371dba1719`, `108ea4a5037560f84a722b86231dc0474baef173`, `3b57a543f7d1936580fb59378318349a7d70b769`.
- **Validation:** awaiting exact-head Android build, JVM and instrumentation CI. This finding is not considered closed until those checks pass.
- **Residual limit:** a request whose socket admission completed before Offline-only commits cannot be recalled; the owner-facing guarantee is that no later JARVIS request begins after the mode change.


### F-OFFLINE-UPDATER-ADMISSION-003 — High — release metadata check could start after Offline-only commit

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/AppUpdater.kt`, release metadata `responseCode` access in `check()`.
- **Trigger:** updater checked the mode before creating the HTTP connection but did not serialize the first socket operation with a concurrent mode save.
- **Impact:** an update metadata GET could begin after Offline-only had committed, despite the earlier policy check.
- **Correction:** wrap the first `responseCode` operation in `JarvisAiModePreferences.withNetworkAllowed`. DownloadManager enqueue already uses the same atomic admission helper and persists its recovery token inside the critical section.
- **Validation:** awaiting exact-head Android and instrumentation CI. Existing Offline-only updater boundary test remains in place; the new shared admission concurrency test covers the lock ordering.
- **Correction commit:** `68260265474c520a2eb0ce91b9539cd8eddeaf83`.


### F-OFFLINE-MODEL-DOWNLOAD-004 — High — explicit local model-download exception requires strict redirect scope

- **Exact location:** `app/src/main/java/com/manekdm13/jarvis/JarvisLocalModelManager.kt` (`openModelDownloadResponse()`, `isAllowedModelDownloadUrl()`, `downloadArtifact()`) and `JarvisAiModePreferences.connectOwnerInitiatedModelDownload()`.
- **Trigger:** the documented Offline-only setup exception permits one owner-started model download. The original generic network guard blocked that action, and automatic HTTP redirect following meant the first-host check did not inspect the final storage/CDN host.
- **Impact:** no exception made it impossible to provision the offline model from a fresh Offline-only installation. Unchecked redirects could allow the exception to connect to arbitrary hosts or follow an HTTPS downgrade.
- **Evidence:** Hugging Face's official “Downloading models” documentation says model bytes are served by separate storage/CDN hostnames and lists eight current HTTPS/443 hosts in addition to `huggingface.co`: `cas-server.xethub.hf.co`, `cas-server.xethub-eu.hf.co`, `transfer.xethub.hf.co`, `transfer.xethub-eu.hf.co`, `us.aws.cdn.hf.co`, `us.gcp.cdn.hf.co`, `cdn-lfs-us-1.hf.co`, and `cdn-lfs-eu-1.hf.co`. Source: https://huggingface.co/docs/hub/en/models-downloading (section “Downloading behind a proxy or firewall”, checked 2026-12-26).
- **Correction:** the private downloader's only Offline-only socket exception validates the exact immutable model URL or an exact hostname in the reviewed Hugging Face CDN/Xet list. Automatic redirects are disabled. Every Location is resolved and validated before the next socket is opened: HTTPS only, default/443 port only, no user-info/fragment, exact host membership, and no more than five redirects. No Authorization/Cookie headers are forwarded. All final bytes remain untrusted until strict 200/206/416 handling, Range/Content-Range checks, content length, exact total size, and SHA-256 pass before verified installation. This is not a general network permission.
- **Regression coverage:** `explicitOwnerStartedModelDownloadIsAllowedInOfflineOnlyWhileOrdinaryNetworkRemainsBlocked`; `offlineModelDownloadExceptionRejectsAlternateHostsBeforeConnecting`; `documentedHuggingFaceCdnRedirectIsValidatedAndArtifactIsVerified`; `rangeHeaderIsPreservedAcrossAnApprovedCdnRedirect`; `redirectToUnapprovedHostIsRejectedBeforeOpeningSecondSocket`; `redirectDowngradeIsRejectedBeforeOpeningSecondSocket`; `redirectChainIsBoundedAndEveryHopIsDisconnected`; and `modelDownloadAllowlistUsesExactHttpsHostsAndRejectsCredentialsOrCustomPorts`. The wider gateway/pairing/updater boundary tests remain in place.
- **Correction commits:** `5d648fc822c8d0700835e30c595e37aa408e3237`, `cffdd5556c32b8442ecd50c068bda03e43d66fc7`, `fd78df40b3a74698ff6d1bb23deb09d2e1e958d1`, `85da915ef04d15c93c10afc4b1676424f29b791d`, `1306bcb32f061bb43cf180af6ea891895ab6525c`, `2d620508b83e94a024e77a77686e7fa9d5f2df06`, `9f4dce5e0abe00174544f2b3b764123b83b9a604`, `4cd14ed7f35830c2cf0388786edef33c90ed3d9b`, `47b8003f5c6bb44bf3f2337c5f456ecf23445c88`, `2804777c9234bf40548373c98bd67ff135c164c5`, `c85d74fa69f6c71693e89f3c8d41b43f45920cb4`.
- **Residual risk:** Hugging Face can change infrastructure hostnames; an unlisted valid CDN host will fail closed until it is researched and explicitly added. This is preferable to a broad `*.hf.co` allowlist. Timeouts, storage exhaustion, and process death during write/atomic rename still need dedicated fault-injection coverage.
- **Validation:** exact-head Android build and instrumented tests are pending. This finding remains open until they pass on the exact PR head. No physical Redmi qualification is claimed.

### F-CI-QUEUE-005 — High — duplicate branch push and PR workflows exhausted useful validation capacity

- **Evidence:** each GitHub Contents API commit on the open feature branch triggered both `push` and `pull_request` workflows. The Actions run list showed paired runs for the same SHAs and a growing set of queued Android jobs. Android concurrency included the commit SHA and did not cancel superseded runs, allowing stale commits to retain independent queue slots. Firecracker used a per-PR concurrency group with `cancel-in-progress: false`, leaving later runs pending behind older attempts.
- **Impact:** exact-head validation was delayed by duplicate and obsolete work. This is a CI orchestration issue, not evidence that the Android code itself failed.
- **Correction:** feature-branch push triggers were removed from Android, income Worker and Firecracker workflows; pull_request remains enabled for feature/fix/docs/test branches, and push validation remains on main. Android and Firecracker now use one PR-scoped concurrency group with `cancel-in-progress: true`, so superseded PR runs are cancelled. Income Worker validation uses the same stable PR identity.
- **Evidence after correction:** latest head `db1894114acc687e55e3a792b4e3925780e51b79` created one PR run per workflow; Firecracker advanced from pending/no jobs to queued unit-test and guest-image jobs. Android and Worker exact-head jobs are queued.
- **Validation:** exact-head workflows remain queued; no pass is claimed. GitHub Actions runner scheduling remains external to this repository and cannot be forced from the available GitHub read/write surface.
- **Correction commit:** `db1894114acc687e55e3a792b4e3925780e51b79`.


### F-OFFLINE-VOICE-SESSION-006 — Critical — active network speech recognizer survived a switch to Offline-only

- **Exact locations:** `JarvisVoiceSessionService.startRecognition()`, its recognizer lifecycle, and `JarvisAiModePreferences.save()`.
- **Trigger:** voice recognition selected the system/network recognizer when a session began in Auto mode without on-device recognition. A later mode change only affected future recognition-plan calculations; the already-created recognizer remained alive and could continue network-backed transcription.
- **Impact:** Offline-only could be selected while an existing voice session still held a network-capable recognizer, violating the live-session privacy boundary.
- **Correction:** mode commits now send a package-scoped internal broadcast. The foreground voice service listens for it, tracks whether its current recognizer is network-capable, cancels/destroys that recognizer when Offline-only is committed, and immediately starts only the on-device recognizer. If on-device recognition is unavailable, the existing fail-closed path stops the session and reports that typed input is required. On-device recognizers are not unnecessarily restarted.
- **Regression coverage:** `JarvisVoiceRecognitionPolicyTest.switchingToOfflineOnlyReplacesAnAlreadyCreatedNetworkRecognizer` verifies the replacement decision for offline, online and already-local recognizers.
- **Correction commit:** `356fd5e0355ec1928fa04af29bceb5b2d702051c` (with lifecycle cleanup follow-up).
- **Validation:** awaiting exact-head Android unit and emulator instrumentation CI. The integration behavior is not claimed as device-verified.


### F-PYTHON-TRUST-001 — Medium — Chaquopy bridge documentation overstated process isolation

- **Exact locations:** `app/src/main/java/com/manekdm13/jarvis/JarvisLocalPythonRuntime.kt`, its KDoc; `app/src/main/python/jarvis_local_runtime.py`, module docstring; `docs/PHONE_LOCAL_PYTHON_RUNTIME.md`; `docs/JARVIS_CORE_CHARTER.md`.
- **Trigger:** the Kotlin bridge claimed Python could not access app-private storage or execute phone actions. That description confused the intended operation allowlist with an OS-enforced isolation boundary.
- **Evidence:** Chaquopy's official FAQ states that Python runs inside the main app process and documents app-private file access. Its official Python API documents importing Java classes and calling Java methods. Sources: https://www.chaquo.com/chaquopy/doc/current/faq.html and https://www.chaquo.com/chaquopy/doc/current/python.html.
- **Impact:** a future engineer could mistake the bridge's JSON schema for a sandbox and inadvertently load user/model-generated code or unreviewed packages into an interpreter sharing the app process identity.
- **Correction:** KDoc, Python module documentation, phone-runtime guide and core charter now explicitly state that embedded Python is trusted first-party in-process code, not a sandbox. They prohibit user-supplied/generated Python, modules loaded from writable storage and unreviewed packages. The documents distinguish current source-level restrictions from underlying app-process privileges and require genuinely untrusted code to use a separately isolated execution environment with independent identity, resource limits and default-deny egress.
- **Regression coverage:** `test_bundled_runtime_source_has_only_reviewed_imports_and_no_dynamic_execution` parses the bundled Python module AST, restricts imports to the reviewed standard-library set and rejects direct calls to `open`, `eval`, `exec`, `compile` and `__import__`. `JarvisCoreCharterTest.charterDoesNotTreatEmbeddedPythonAsASecuritySandbox` verifies the offline model's runtime instruction describes the trust boundary. These are source-governance controls, not sandbox verification.
- **Correction commits:** `8004c981b4185b40a2ab6a014e7d5b2458867a8f`, `248e678d1a85104a33c38616af69bb9f258cb8ed`, `fbb209123ac0fd7e2efbf542408341be2f2d4ec4`, `8105c108f72b2dc23cef51158e86f5248346fbff`, `00624827a61ad0299b784d2f18c79e6df0c158cd`, `60fbd3166358a517e2a48d5c1e237be2c40c8950`, `087c7e12bcce291cf2a8b43de8b05d02335d75d7`, `8aa862ddf54fbe1722b640b90abc0ab418633488`.
- **Residual risk:** source-policy tests do not isolate a compromised or malicious Python module/dependency. Do not expand the embedded interpreter to user-supplied code or plugin execution. If this capability is ever required, design and independently qualify a true isolated execution environment before exposing it.
- **Validation:** exact-head Android build, JVM tests, emulator instrumentation and physical-device tests remain pending. No isolation claim is made.

### Latest exact-head evidence — 2026-12-26

- PR #377 is open and draft, targeting `main`, at exact head `8aa862ddf54fbe1722b640b90abc0ab418633488`. PR #376 is merged.
- Exact-head Actions: Android run `51960539010` pending; Firecracker run `51960539087` pending; Income Worker run `51960539021` in progress. These are not passes.
- The current source includes the LiteRT-LM decode-token output-budget guard, a model-installed device probe for the benchmark metric, narrowly scoped Offline-only model download access, Chaquopy trust-boundary documentation, and source-policy regression tests for the embedded Python module.
- Physical Redmi Note 13 4G model performance, GPU driver compatibility, Python process/security assumptions, voice-language-pack support, thermal/battery impact and sustained HyperOS lifecycle remain unqualified.
- No merge, release, deployment, production access, paid activation or device/APK installation was performed.



### Latest exact-head engineering snapshot — 2026-12-26

- PR #377 remains open/draft, base `main`, at source/test head `c85d74fa69f6c71693e89f3c8d41b43f45920cb4`. PR #376 is merged.
- Exact-head Actions have not been confirmed for this latest commit yet. Earlier head `2804777c9234bf40548373c98bd67ff135c164c5` had Android run `51961137104` pending, Firecracker run `51961137204` pending, and Worker run `51961137070` in progress at `Install Worker dependencies`. Those runs do not validate subsequent redirect regression commits.
- The current change set includes manual five-hop HTTPS redirect validation for the pinned Hugging Face model artifact, exact official CDN hostname allowlisting, and instrumentation tests for approved CDN redirects, malicious/downgrade redirects, range preservation, and redirect loops. The Chaquopy in-process trust-boundary corrections and LiteRT-LM v0.21 output-token guard remain in the same PR.
- Exact-head Android compile, JVM tests, instrumentation, Worker validation and Firecracker qualification must complete before review can advance. The physical Redmi Note 13 4G still needs on-device inference, Adreno frame pacing, memory, thermal/battery, voice and HyperOS lifecycle qualification.
- No merge, deployment, release, production access, paid activation, or device/APK installation was performed.



## Latest exact-head engineering review — 2026-12-27

PR #377 remains open and draft against `main`. Current reviewed source head at the time of this update: `da9c868f9fe9a181c488e6501abc358a1fb6de80`. No merge, release, deployment, production traffic/data access, paid-service activation, or Android installation was performed.

### Corrective work added in this review

- **Installed offline model recovery:** an installed model after process restart is marked `VERIFICATION_REQUIRED`. Router admission only lets the provider reach the existing pinned size/SHA-256 verifier; engine initialization and inference remain strictly after successful verification. Model repair invalidates the cached verification flag before download/repair.
- **Owner approval:** consequential signing now requires Android 11/API 30+, a secure screen lock, hardware-backed Keystore storage and a fresh per-operation `AUTH_DEVICE_CREDENTIAL` authorization. The prompt permits only `DEVICE_CREDENTIAL` (PIN, pattern or password); it has no biometric fallback. The new key alias is `jarvis_owner_approval_p256_v2_device_credential`. The Worker public JWK, owner ID and key ID have **not** been changed in Cloudflare. Owner-approved remote operations therefore remain unavailable until an administrator independently verifies and pins the new public key out of band.
- **Updater metadata:** GitHub release metadata is now read with a 1 MiB hard byte limit and strict UTF-8 decoding before JSON parsing.
- **Worker dependencies:** `worker/package-lock.json` was generated by the CI Node 22/npm runner and committed. Worker CI and the isolated validation runner now use `npm ci`, with lifecycle scripts disabled in the sandbox. The Worker validation workflow runs a high-severity audit. GitHub Actions are pinned to verified Node 24-compatible release commit SHAs; Gradle uses the open-source `basic` cache. Dependabot is configured for reviewed action and Worker dependency updates.
- **Public-page browser egress:** the reader now validates each browser request URL (initial navigation, redirect and subresource) before continuing it, rejects non-HTTPS/nonstandard-port URLs and private/special-use IP/hostname forms, and has adversarial unit tests. This is defense-in-depth, not a complete DNS-rebinding control: the Cloudflare Browser binding must retain platform-level public egress isolation. No live browser egress or staging qualification is claimed.

### Exact-head validation evidence

- **Income research Worker validation:** run `52126066829` completed successfully on this exact head. Steps passed: locked npm install, `npm audit --audit-level=high` (0 high-severity vulnerabilities reported), all Worker tests, TypeScript type-check, all D1 migrations on a fresh local database, and Worker deployment-bundle dry-run. The dry-run did not deploy.
- **Android:** run `52126066813` has passed the live-self-improvement integration job and the Worker type-check job. Android debug build and emulator smoke test were still in progress at the last poll.
- **Firecracker:** run `52126066775` was pending and did not yet expose job records at the last poll. It is not a pass.
- These results must be refreshed against the latest commit after any subsequent source changes. Earlier workflow results do not substitute for exact-head evidence.

### Remaining release blockers

1. Android debug APK build and emulator instrumentation must complete successfully on the exact head, with build/emulator diagnostic artifacts inspected.
2. Firecracker host/guest qualification must complete successfully on the exact head. A pending workflow is not qualification of a production host.
3. The owner must deliberately provision the new public owner key on the intended Worker environment after independent fingerprint verification. No automatic pin migration is allowed.
4. The physical Redmi Note 13 4G must pass model integrity, Adreno 610 GPU startup/inference, CPU fallback, frame pacing, sustained memory, thermal/battery, Android on-device speech, offline TTS, radio-off Offline-only, and HyperOS process-lifecycle acceptance. CI/emulator results cannot establish these properties.
5. The deployed Worker environment, real provider credentials/scopes, D1 production schema, dedicated Firecracker host/key custody and real marketplace account/payout qualifications remain separate operational gates. Synthetic tests and local D1 migrations do not qualify live services.

**Readiness decision:** not production-ready yet. The corrective code and CI work materially improve security and reproducibility, but Android/emulator and Firecracker results are not complete, owner-key provisioning is intentionally outstanding, and the Redmi has not been physically qualified.
