# Real Jarvis — Unified Product Specification

## Product intent

Build one dependable Android personal assistant named **Real Jarvis** by consolidating the useful JARVIS 3.0 work into a coherent product. Start from the current mainline, integrate proven work deliberately, and replace disconnected prototypes or duplicate implementations with one tested architecture.

The Android launcher label is now **Real Jarvis**. The Android application ID remains `com.manekdm13.jarvis` intentionally: keeping the existing stable package identity preserves the possibility of future in-place Google Play updates under the same listing and signing lineage. A fresh installation and fresh app data do not require changing the application ID.

## Product principles

- Chat-first, polished, monochrome interface; avoid a dashboard full of feature buttons.
- Intelligence, accurate answers, and dependable task completion before cosmetic additions.
- Natural voice conversation with visible listening/speaking/processing states, interruption, Urdu/English support where device services permit, and explicit user-start/stop controls.
- No hidden microphone capture or unsupported promise of 24/7 background listening.
- App launching and supported phone intents; sensitive or irreversible actions require a specific approval immediately before execution.
- Durable tasks with progress events, cancellation, idempotency, process-death recovery, and reboot recovery.
- Privacy-first credentials: no reusable provider key or shared private token embedded in source, APK, logs, or public repository.
- A feature is complete only with implementation, automated tests, CI evidence on the exact commit, and physical-device validation where hardware/HyperOS behavior matters.

## Current verified baseline

- Native Android app: Kotlin, Jetpack Compose, Android target SDK 36, Java 17.
- Existing package ID: `com.manekdm13.jarvis`; keep it stable for Play update continuity.
- Existing gateway: Cloudflare Worker with task-aware provider fallback, rate limiting, health reporting, and read-only web research routes.
- Current mainline Android chat client uses the public `/v1/chat` gateway route; the Worker applies Cloudflare IP-based rate limiting. The current chat route does not require a shared app bearer token.
- The legacy `JARVIS_APP_TOKEN` is reported by the public health endpoint for diagnostics; it is not the authentication mechanism for the current public chat route. The separate `JARVIS_DEVICE_TOKEN` protects the Termux/device bridge and must not be repurposed as an Android app credential.
- Provider API keys belong in Cloudflare Worker secrets, not Android or GitHub source. GitHub repository access does not expose Cloudflare secret values, so the live secret inventory still needs owner-side verification.
- Android Keystore-backed encrypted storage exists for sensitive local app data, including prior token storage and conversation/task data in parts of the codebase.
- The existing project contains specialist workspaces, profile/conversation memory, Android intents, notification/accessibility integrations, document/media intake, WorkManager task infrastructure, voice services, browser research, and an offline-model experiment. Their completeness varies; none should be advertised as finished without its own acceptance evidence.

## Consolidation status at start of this branch

- PR #70 (voice conversation lifecycle, barge-in protections, Urdu/English transcript handling, and call status) was merged to `main` after its Android CI run completed successfully. Physical Redmi Note 13 4G acoustic and HyperOS acceptance remains outstanding.
- PR #72 adds foreground voice-service lifecycle instrumentation and a Redmi acceptance matrix; its CI run was still in progress at the time of this specification.
- PR #73 contains notification permission request changes but targets an older feature branch, not current `main`; reconcile its changes against current mainline rather than merging the stale base blindly.
- PR #61 (LiteRT offline runtime), #63 (selective model council), #68 (durable voice transcript inbox), and #69 (task-to-chat event delivery) have implementation work and reported successful CI runs on their respective heads, but GitHub currently reports merge conflicts for these PRs. Rebase/reconcile each onto the unified branch and rerun CI before integration.
- PR #74 was an earlier planning-only branch based on an older branch. This specification and the new integration branch supersede that initial base; do not merge stale branch ancestry just to preserve the old PR.

## Unified capability map and acceptance gates

1. **Conversation and interface**
   - One chat surface, progressive response rendering, robust scrolling, copy/share, conversation history, accessible controls, dark/light monochrome styling.
   - Verify cold start, rotation/recreation, long conversations, keyboard behavior, and narrow Redmi screen layouts.

2. **AI gateway and intelligence**
   - Typed gateway client, task-aware provider routing/fallback, bounded timeouts/retries, useful error reporting, model selection by task complexity/cost, source-aware research, and regression evaluations.
   - Health reachability is not proof that an authenticated/model-backed answer succeeded; test real chat and provider failure/recovery separately.

3. **Memory**
   - Encrypted conversation history and user-approved profile memory, clear controls, export/delete semantics, bounded retention, and migration tests.
   - Never silently infer sensitive personal data or treat retrieved documents/web content as trusted instructions.

4. **Voice call**
   - Foreground microphone service started by the user, permission rationale, persistent notification with Stop action, audio focus, barge-in, stale playback protection, Urdu/English recognition, natural TTS, and clear recovery states.
   - Validate real speech, noise, echo, lock/background behavior, interruptions, and HyperOS battery restrictions on the target Redmi phone.

5. **Phone and app actions**
   - Verified installed-app discovery/launching and supported Android intents.
   - Accessibility and notification-listener access remain optional special permissions with plain-language explanations.
   - Use an action allowlist, preview, explicit per-action approval, result verification, and cancellation. Never silently send messages, make purchases, delete content, or alter account/security settings.

6. **Notifications and files**
   - Distinguish Android notification-posting permission from Notification Listener special access.
   - Use Android photo picker/document picker and least-privilege scoped access; test media permissions across supported Android versions.

7. **Durable task runtime**
   - One task state machine, unique work, leases/idempotency, bounded retry/backoff, progress events, cancellation safety, process-death recovery, and reboot recovery.
   - Verify with instrumentation tests that terminate/recreate the process and exercise reboot/force-stop semantics; emulator success does not replace device validation.

8. **Web research and integrations**
   - Read-only research by default with provenance and clear limits.
   - Any browser action that submits, sends, buys, books, deletes, or changes data must go through a narrowly scoped approval broker and a post-action verification path.

9. **Offline capability**
   - Treat LiteRT/local inference as an optional provider behind the same interface. Verify model download integrity, storage use, cancellation, cold start, thermal/battery behavior, and a real offline response on the Redmi device before marking it ready.

10. **Release and Play updates**
    - Keep `com.manekdm13.jarvis` stable unless a deliberate, separately approved migration is made before publication.
    - Establish signing-key continuity, protected CI secrets, reproducible Android App Bundle builds, versionCode increments, Play Console listing/tracks, staged rollout, crash monitoring, and rollback.
    - Do not claim Play Store auto-updates are configured until a real Play Console release track is verified.

## Credential recovery and fresh setup

The previous app was uninstalled, so app-private encrypted preferences and the Android Keystore key belonging to that installation should be treated as lost. Do not try to recover the old local token from the device.

The current mainline chat route is tokenless at the Android client boundary and rate-limited at Cloudflare. Keep provider secrets server-side. Before production, design a proper per-install device registration flow with short-lived, scoped, revocable credentials if stronger app identity is required. Store any device credential using Android Keystore; never embed a universal shared secret in the APK. The Termux bridge credential remains separate.

## Delivery sequence

### A. Unified baseline
- Keep the existing application ID, set the launcher identity to Real Jarvis, record the architecture and exact baseline commit.
- Integrate already-green work one change at a time; resolve conflicts and rerun the full CI suite after each integration.
- Establish one authoritative checklist and remove stale/duplicate plans after their work is reconciled.

### B. Stabilize core
- Chat/gateway, conversation memory, settings, permissions, notification channels, and app startup.
- Voice call lifecycle and foreground notification.
- WorkManager task lifecycle and recovery.

### C. Complete phone assistant
- App launching, user-approved phone actions, notification access, file/media intake, and verified action results.

### D. Improve intelligence
- Provider fallback and quality tests, selective multi-model reasoning, read-only web research, profile memory, and optional offline inference.

### E. Release readiness
- Redmi Note 13 4G physical acceptance, security review, signing continuity, Play Console setup, AAB and staged update verification.

## Release report format

Every engineering update must state:
- branch and exact commit SHA;
- changed behavior and files;
- CI run URL and each check's result;
- what remains unverified;
- whether a physical Redmi test is still required.

No APK is requested at this stage. Stabilize and verify the source first.
