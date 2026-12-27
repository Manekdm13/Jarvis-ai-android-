# Owner Device-Credential Tool Approval Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Connect Android device-credential owner signing to a Worker route that verifies a pinned owner key and executes only the exact signed tool/input once.

**Architecture:** Keep the Android private key in Android Keystore; add a separate exact-action envelope; pin the public JWK and owner/key IDs in Worker configuration; authenticate the Android paired device; verify the owner signature; route the exact signed proposal with only `owner:approval`; rely on D1 atomic consumption before side effects.

**Tech Stack:** Kotlin, Android Keystore and BiometricPrompt DEVICE_CREDENTIAL mode, Cloudflare Workers TypeScript/WebCrypto, D1, Node test runner, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-20-owner-device-credential-tool-approval-design.md`

## Global Constraints
- Never trust a public key, owner ID, scope, tool name, or verified flag supplied outside the signed envelope and pinned Worker configuration.
- The signed envelope schema is version 1 and expires no later than 2 minutes after issue time.
- Sign exactly canonical JSON of schema_version, owner_id, signing_key_id, approval_id, tool_name, input, issued_at_ms, expires_at_ms.
- Worker grants only `owner:approval`; additional required scopes must independently pass.
- Consume the approval atomically before idempotency reads or tool side effects.
- No merge, deployment, remote migration, APK release/install, or real external action.

## Review Focus
- DER signatures with unnecessary leading zeros, negative integers, truncation, or trailing bytes must be rejected.
- Valid signatures paired with changed input or changed tool names must be rejected.
- A stale/future-dated envelope or mismatched owner/key ID must be rejected.
- A correctly signed request from an unpaired/revoked Android device must be rejected.
- Missing extra tool scopes or unavailable D1 must prevent execution.

---

### Task 1: Worker owner-signature verifier

**Files:**
- Create: `worker/src/owner_action_approval.ts`
- Create: `worker/test/owner_action_approval.test.mjs`
- Modify: `worker/src/index.ts` (Worker Env configuration types only in this task)

**Interfaces:**
- Produces: `verifyOwnerActionApprovalEnvelope(env, envelope, nowMillis?)` returning verified `OwnerActionApproval` or a typed safe failure.
- Consumes: existing `OwnerActionApproval` type from `tool_registry.ts`.

- [ ] Write tests for exact envelope validation, canonical bytes, DER-to-P1363 conversion, pinned JWK verification, expiry, identity mismatch, tampered tool/input, and missing configuration.
- [ ] Run Worker test command and confirm the new tests fail for missing verifier.
- [ ] Implement strict verifier; reject unknown fields and non-safe-integer numbers; enforce max 2-minute lifetime and a small request/input size.
- [ ] Run targeted tests and full Worker test suite.
- [ ] Commit verifier and tests.

### Task 2: Trusted Worker execution endpoint

**Files:**
- Modify: `worker/src/index.ts`
- Create or modify: Worker tests for owner action route.
- Reuse: `worker/src/tool_registry.ts`, `worker/src/tool_router.ts`, `worker/src/owner_approval_store.ts`.

**Interfaces:**
- Consumes: `verifyOwnerActionApprovalEnvelope` from Task 1.
- Produces: `POST /v1/owner/actions/execute`, authenticated by existing paired-device signature headers.

- [ ] Write route tests proving no execution on invalid owner signature, wrong paired device, altered input, missing config, missing extra scope, replay, or D1 failure.
- [ ] Run targeted route tests and confirm the new route is absent/fails.
- [ ] Extract the request-scoped server-owned tool registry builder so chat and owner-action execution use the same registered tools and policies.
- [ ] Authenticate the paired Android device using the existing gateway authenticator; verify the owner envelope; execute only the signed tool/input with `grantedScopes: ["owner:approval"]`.
- [ ] Confirm the existing D1 one-time approval store consumes before side effects.
- [ ] Run route, tool registry, chat routing, device pairing tests, full Worker suite, and TypeScript type-check.
- [ ] Commit route and tests.

### Task 3: Android device-credential signing and explicit approval UI

**Files:**
- Modify: `app/src/main/java/com/manekdm13/jarvis/JarvisOwnerApprovalSigner.kt`
- Modify: `app/src/main/java/com/manekdm13/jarvis/AiGatewayClient.kt`
- Modify: `app/src/main/java/com/manekdm13/jarvis/MainActivity.kt`
- Create: Android unit tests for exact-action envelope construction and canonicalization.

**Interfaces:**
- Produces: exact-action signing callback and `AiGatewayClient.executeOwnerApprovedAction(baseUrl, signedEnvelope)`.
- Consumes: Task 1 envelope schema and Task 2 route.

- [ ] Write failing tests for exact envelope fields, generated approval ID, 2-minute expiry, canonical bytes, and invalid tool/input.
- [ ] Run Android unit tests and confirm they fail because the exact-action API does not exist.
- [ ] Add a separate signer method; preserve the Firecracker mission signer unchanged.
- [ ] Add an explicit confirmation dialog showing exact tool and canonical input before a BiometricPrompt configured for DEVICE_CREDENTIAL only; cancel must create no request.
- [ ] Post the signed envelope using existing paired-device signed headers; never put private key or bearer secrets in request body.
- [ ] Run targeted Android unit tests, full unit suite, debug build, and emulator smoke.
- [ ] Commit Android integration and tests.

### Task 4: Operational pinning guide and end-to-end verification

**Files:**
- Create: `docs/security/owner-device-credential-tool-approval.md`
- Modify: CI tests only if needed.

**Interfaces:**
- Documents exact Worker variable names and safe owner public-key pinning procedure.
- Does not automate or perform remote secret/variable changes.

- [ ] Document how the owner obtains the public registration, verifies the fingerprint, and pins the three public Worker variables.
- [ ] Document key rotation/revocation limitations and fail-closed behavior.
- [ ] Run all relevant Worker and Android CI workflows on the feature branch.
- [ ] Review diff for trust-boundary violations; confirm no deploy, remote migration, merge, or real external action occurred.
- [ ] Keep PR draft until the owner explicitly authorizes any later integration/release.


Implementation note: The active signer requires API 30+, a secure Android screen lock, hardware-backed Keystore, `AUTH_DEVICE_CREDENTIAL` for per-use authorization, the `DEVICE_CREDENTIAL`-only prompt, and a new key alias. Worker key re-pinning is an out-of-band administrator operation and remains a release gate.
