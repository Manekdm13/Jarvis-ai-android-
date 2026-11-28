# JARVIS 3.0 Engineering Audit and Recovery Plan

**Audit date:** 2026-11-28  
**Audited branch:** `feature/jarvis-3-0-21-sections`  
**Audited commit:** `ad5962cf613e998455dcb618670752d0bc2e63bd`  
**Working branch:** `fix/jarvis-core-3-0-p0`  
**Target physical device:** Redmi 13 only

## Executive assessment

JARVIS has a useful Android + Cloudflare foundation, but the current branch is not a finished personal AI operating system. The 21-section hub is a navigation/catalogue and shared-assistant experience; it must not be represented as 21 fully implemented specialist systems. This audit separates verified implementation from roadmap intent.

## Verified findings

1. **CI is currently not diagnosing code.** Recent push run `46161160781` (run 337, commit `ad5962c`) is marked failed, but GitHub's jobs endpoint returns an empty `jobs` array and the commit has zero check-runs. The previous run `46160169530` has the same observed symptom. Since no job or step ran, there is no evidence yet that Kotlin, Gradle, Worker tests, or emulator tests caused these failures. Investigate Actions execution/dispatch before changing application code to guess at a build error.
2. **The workflow already defines three validation jobs** (Worker validation, Android debug build, emulator smoke test) and uploads build/test diagnostics. The release job is manual-only and requires four signing secrets. CI debug artifacts are not equivalent to a signed release.
3. **The Android app identity needs a deliberate release decision.** The current `applicationId` is `com.manekdm13.jarvis.preview`. Changing it later can make Android treat the production app as a different package, so do not change it casually; first establish whether existing installed user data must be retained and which signing key is authoritative.
4. **The Android UI/orchestration is concentrated in a very large `MainActivity.kt`.** This makes feature work and regression isolation harder. Refactor incrementally behind tests; do not attempt a risky wholesale rewrite.
5. **The 21-section catalogue is not 21 independent implementations.** The current PR description itself says specialist sections share the central assistant and that finance/health data providers, broad offline inference, wake-word operation, and automatic communication sending are not complete.
6. **The gateway is a provider-fallback chat foundation.** The Android client receives reply text; a structured task/tool execution contract, source metadata, task status, and consistent error classification are still needed before it can safely orchestrate specialist actions.
7. **Offline intelligence is not yet equivalent to online intelligence.** Cloudflare Workers AI and remote model providers require connectivity. Offline mode should initially promise local memory, saved content, device-native speech where supported, calculations, and a small set of local actions—not full cloud-model reasoning.
8. **The Termux agent is a constrained task poller, not an autonomous code-repair agent.** It can run an allowlisted set of diagnostics/tests but cannot independently author, validate, and merge arbitrary fixes.

## Priority recovery sequence

### P0 — establish a reproducible build
- Determine why GitHub reports failed runs with zero jobs/check-runs.
- Once jobs execute, capture the first real failing step and fix that specific cause.
- Keep Worker tests/type-check, Android debug assembly, and emulator smoke tests separate so failures are attributable.
- Ensure a debug APK artifact is uploaded only after a successful build and retain enough diagnostics to reproduce failures.

### P1 — stabilize the Android/gateway contract
- Exercise authenticated Android-to-Worker chat end to end, including provider fallback, timeouts, empty responses, unauthorized requests, and offline/network loss.
- Return a versioned structured response containing reply, provider/model, request/task ID, duration, error classification, and optional source/tool metadata. Never return secrets.
- Keep consequential phone actions behind fresh, action-specific user approval.
- Preserve the current package ID and signing identity until the install/upgrade path is explicitly verified.

### P2 — make the 21 sections genuinely useful
- Define an explicit capability contract for every section: supported user intents, actual tools/data sources, input/output schema, permissions, failure behavior, and automated tests.
- Build a shared specialist registry and tool interface; do not create 21 unrelated chat prompts or 21 duplicated model clients.
- Mark a section complete only after its acceptance tests pass. Unsupported live data must be labelled unavailable, not fabricated.

### P3 — controlled architecture improvements
- Extract gateway networking, specialist routing, task execution, memory, and Android action handling from the activity in small, independently testable changes.
- Preserve existing encrypted memory/task data and migration compatibility.
- Add regression tests before moving behavior.

### P4 — release and Redmi 13 validation
- Build the debug APK from a green CI run.
- Verify package/version/signature metadata and install/upgrade behavior.
- Run emulator tests and provide the APK artifact.
- Physical Redmi 13 testing remains a separate device-side gate; do not report it as passed until actual device results are received.

## Definition of done

A JARVIS 3.0 release candidate is ready only when:
- GitHub Actions jobs actually execute and the required checks pass.
- Worker tests and Android build pass.
- Emulator smoke tests cover launch, chat/error states, section navigation, encrypted memory/task flows, and approval-gated handoffs.
- All 21 sections have documented real capability boundaries and passing tests for the functionality claimed.
- No secrets are embedded in the APK or exposed in logs.
- Package/signing compatibility is understood.
- A debug APK artifact is available, and Redmi 13 physical validation is clearly recorded as passed or still pending.

## Explicit non-goals for this recovery branch

- No package ID or signing-key rotation without an install/data migration plan.
- No automatic sending, calling, payments, trading, or other consequential actions without explicit user approval.
- No claim of full offline LLM capability until a local model is implemented and benchmarked on the target device.
- No claims that all 21 specialists are complete based on section names, UI cards, or prompts alone.


## Newly confirmed CI evidence

A prior pull-request run for PR #34 (run `46142347857`, tested commit `71361b9b909f9905404f82351b57d288adbfbc13`) did execute all three jobs:
- Worker tests, TypeScript type-check and Worker dry-run deployment: **passed**.
- Android debug APK assembly and artifact upload: **passed**. The APK artifact was produced from this older commit and is not the latest recovery build.
- Emulator instrumentation: **failed 2 of 13 tests**. The failures were:
  - `sectionHubOpensARealSpecialistWorkspace`: the expected 21-section hub heading was not displayed after navigation.
  - `launchShowsAssistantAndApprovalPolicy`: the chat text-entry field was not displayed after selecting Chat.
  The other 11 instrumentation tests passed, including encrypted memory, encrypted profile, task ledger/migration, approval policy, communication handoffs, and the catalogue-level 21-section check.

A second CI issue was found in the default-branch workflow: its push branch filter allowed only `main` and `fix/jarvis-chat-gateway-ci`, omitting the active JARVIS 3.0 development branch. PR #40 proposes adding the active development and recovery branches to that allowlist. Its pull-request run `46168952503` has started; Worker validation has passed, while Android build and emulator jobs were still running at the time of this update.

The older APK artifact is available in GitHub Actions run `46142347857`, but it must not be called the finished JARVIS 3.0 build because it predates the latest branch head and its emulator suite failed.


## CI trigger repair follow-up (2026-11-28)

- CI trigger repair PR #40 was merged to `main` (merge commit `d557c868870273d27cc4a6c7366bb19de17ff255`).
- The navigation regression test now scrolls the actual `Chat` and `21 Sections` navigation controls into view and asserts the visible chat composer placeholder and section-hub heading with strict `assertIsDisplayed()` checks.
- Emulator suite run `46170211194` passed on the CI-recovery branch. The Android application sources (`MainActivity.kt`, `JarvisSections.kt`, and `AiGatewayClient.kt`) match the 21-section feature branch byte-for-byte at this audit point. The feature branch's new push run `46171361394` still reported zero jobs, so its own complete CI validation remains outstanding.
