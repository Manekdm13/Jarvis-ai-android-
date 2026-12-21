# Constant-Time Artifact Token Verification Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox syntax for tracking.

**Goal:** Remove direct string equality from public income-artifact bearer-token verification and compare fixed-length SHA-256 digests with Cloudflare Web Crypto's constant-time comparison.

**Architecture:** Hash every supplied bearer token into a 32-byte SHA-256 digest, validate and decode the stored 64-character hexadecimal digest to exactly 32 bytes, then compare the two fixed-length byte arrays with `crypto.subtle.timingSafeEqual`. Invalid stored digest data fails closed. The endpoint and token storage format remain unchanged.

**Tech Stack:** TypeScript, Cloudflare Workers Web Crypto, Node.js test runner, Wrangler.

**Spec:** Cloudflare Workers Web Crypto `SubtleCrypto.timingSafeEqual`: https://developers.cloudflare.com/workers/runtime-apis/web-crypto/#timingsafeequal

## Global Constraints

- Existing bearer tokens remain 32 cryptographically random bytes encoded as base64url.
- Only a SHA-256 digest of the bearer token is stored in D1.
- Never log, persist, or return the bearer token except in the one-time artifact URL created for the owner.
- All malformed or mismatching token digests fail closed.
- The digest comparison operands must always be exactly 32 bytes.
- No production database, secrets, deployment, or marketplace operations are part of this change.

## Review Focus

- A token with a different length must still be hashed to a fixed 32-byte digest before comparison.
- A stored digest with invalid hex characters must be rejected without throwing.
- A stored digest with the wrong length must be rejected without passing unequal-length arrays to the comparison API.
- A valid stored digest must authorize only the exact bearer token.
- Existing expiry, artifact-integrity, owner-read, and content-type behavior must remain unchanged.

---

### Task 1: Constant-time artifact bearer-token digest comparison

**Files:**
- Create: `worker/test/income_artifact_token_constant_time.test.mjs`
- Modify: `worker/src/income_artifact_store.ts`

**Interfaces:**
- Add exported testable helper `artifactBearerTokenMatchesDigest(token: string, expectedDigestHex: string): Promise<boolean>`.
- The production `readIncomeArtifact` path must call this helper; it must not compare digest strings directly.

- [ ] **Step 1: Write the failing test**
  Create tests that verify:
  - the exact token matches its SHA-256 hexadecimal digest;
  - a different token (including a different-length token) does not match;
  - malformed and wrong-length stored digests return `false` and do not throw.

- [ ] **Step 2: Run the Worker test suite and verify RED**
  Run: `cd worker && npm test`
  Expected: the new test fails because `artifactBearerTokenMatchesDigest` is not exported yet.

- [ ] **Step 3: Implement the helper**
  In `worker/src/income_artifact_store.ts`, hash the supplied token with Web Crypto, validate the stored digest as exactly 64 lowercase hexadecimal characters, decode it to 32 bytes, and compare with `crypto.subtle.timingSafeEqual`. Replace the existing digest-string equality in `readIncomeArtifact` with the helper.

- [ ] **Step 4: Run the full Worker validation**
  Run: `cd worker && npm test && npm run typecheck && npx wrangler deploy --dry-run --outdir dist`
  Expected: the entire Worker test suite, TypeScript check, and deployment bundle dry-run exit successfully.

- [ ] **Step 5: Commit**
  Commit the test and implementation as one focused security change.
