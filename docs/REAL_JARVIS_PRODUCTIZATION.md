# Real Jarvis — Productization Plan

## Product goal
Turn the existing JARVIS Android project into a dependable, installable Android personal assistant named **Real Jarvis**, reusing the existing implementation rather than creating a disconnected prototype.

## Product principles
- Intelligence and reliable task completion before cosmetic features.
- Chat-first, polished black/white interface; no dashboard full of feature buttons.
- Natural, low-latency voice conversation with barge-in, clear listening/speaking states, and Urdu/English recognition where supported.
- User approval gates for sensitive, destructive, financial, messaging, and other irreversible phone actions.
- Durable task execution with cancellation, process-death recovery, reboot recovery, and observable status.
- Honest capability reporting: no claim that an action, permission, test, or integration works without evidence.
- Redmi Note 13 4G / HyperOS is the primary physical-device acceptance target.

## Consolidated capabilities to preserve and finish
1. AI gateway routing, provider fallback, timeouts, retries, and useful error messages.
2. Conversation history and user-approved persistent memory.
3. Encrypted local credential storage using Android Keystore.
4. Voice conversation, speech recognition, text-to-speech, interruption, and permission handling.
5. Notification permission and separately user-granted Notification Listener access.
6. Accessibility integration and app launching, with explicit permission education and approval for consequential actions.
7. Personal file/gallery intake with scoped permissions and user-selected folders.
8. Task planning, execution, durable WorkManager scheduling, recovery after process death/reboot, and cancellation safety.
9. Web research/agent workflows with clear approval checkpoints.
10. Automated unit, instrumentation, gateway, and device smoke tests.

## Security and credentials
- Never embed a reusable private gateway token, API key, signing password, or Play Console credential in source code or an APK. APK contents can be extracted.
- Keep per-device credentials encrypted at rest with Android Keystore; minimize token lifetime and scope.
- Prefer authenticated device provisioning / short-lived device credentials from the existing gateway, with server-side provider secrets held only as Worker secrets.
- Redact credentials from logs, crash reports, analytics, and diagnostics.
- Do not commit signing keys or Play credentials. Release signing must use protected CI secrets.

## Distribution and updates
- Android package identity and signing certificate must be stable for Play Store in-place updates.
- Google Play updates require a Play Console app listing, verified developer account, release signing configuration, versionCode increments, and Play review/rollout. CI can prepare signed bundles only after the owner supplies the required protected secrets and Play Console access.
- Do not claim Play Store auto-updates are configured until a real Play Console release track is configured and verified.
- Keep internal/test distribution available before production rollout.

## Delivery phases and acceptance gates
### Phase 0 — Product identity and baseline
- Confirm whether Real Jarvis replaces the currently installed JARVIS package or is a separate install.
- Preserve current working features and credentials where safely migratable.
- Record baseline branch, CI status, open PRs, and known failures.

### Phase 1 — Stable foundation
- Fix notification and microphone permission declaration/request flows.
- Add a clear in-app permissions explanation and deep links to Android special-access settings.
- Verify notification channels and distinguish POST_NOTIFICATIONS from Notification Listener access.
- Verify encrypted token save/load and safe first-run provisioning.
- Build and run tests on CI; validate on Redmi Note 13 4G.

### Phase 2 — Conversation and voice
- Refine chat typography, streaming response presentation, scroll behavior, and accessible states.
- Improve voice session lifecycle, barge-in, audio focus, errors, Urdu/English recognition, and natural TTS.
- No always-on background microphone claim unless Android foreground-service requirements and battery/privacy behavior are implemented and tested.

### Phase 3 — Phone actions and agent runtime
- Implement verified app launching and supported Android intents.
- Keep accessibility and notification access opt-in and explain their scope.
- Enforce approval gates for consequential actions.
- Verify durable task execution, process-death/reboot recovery, cancellation, and idempotency.

### Phase 4 — Release engineering
- Configure production application ID and stable signing.
- Add reproducible release build and Android App Bundle pipeline.
- Add versioning, changelog, staged rollout, crash monitoring, and rollback process.
- Configure Play Console only with the owner's account and credentials.

## Definition of done
A feature is complete only when its implementation exists, automated tests pass, CI evidence is green, and device-dependent behavior has been verified on the target Redmi phone. APK/AAB creation is not proof of runtime correctness.
