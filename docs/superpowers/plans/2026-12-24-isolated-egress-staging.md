# Isolated resolver-pinned egress staging Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a private, isolated staging Worker and resolver-pinned Node.js egress service with independently inspectable security qualification.

**Architecture:** A dedicated Cloudflare Worker uses a VPC Service binding and a short-lived OIDC token to call a loopback-only Node.js 26 HTTPS service through an ephemeral Cloudflare Tunnel on a GitHub-hosted runner. The VPC Service uses a private origin CA, `verify_full`, and an mTLS client certificate; Node requires that client certificate. The service uses pinned DNS-over-HTTPS, pinned HTTPS sockets, nonce replay protection, and a per-UID default-deny firewall.

**Tech Stack:** Cloudflare Workers VPC, Wrangler, Cloudflare Tunnel, Node.js 26 Active LTS, `jose`, Linux iptables/ip6tables, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-24-isolated-egress-staging.md`

## Global Constraints

- Production official-page reader remains disabled.
- No production Worker, D1, Workflow, Browser, AI, rate-limit, or secret binding is used.
- No public Node listener, custom DNS/hostname route, paid VM, paid domain, or production deployment is created. Only a temporary bearer-protected `workers.dev` qualification route is allowed for the staging Worker.
- Staging Worker identity is exact-match OIDC only; Preview tokens are rejected.
- Node egress uses complete A/AAAA validation and a custom pinned socket lookup.
- DNS resolution uses pinned HTTPS to Cloudflare DoH; plaintext DNS is removed.
- Node listener is HTTPS+mTLS, loopback-only, non-root, default-deny firewalled, and response-size/time bounded.
- All live Cloudflare resources are ephemeral and removed by workflow cleanup.
- No merge, production activation, release, or install without explicit authorization.

## Review Focus

- DNS rebinding and mixed A/AAAA responses must never reach an unvalidated socket.
- OIDC tokens from Preview, another Worker, another account, or another audience must be rejected.
- Nonce replay at the maximum future-clock-skew boundary must remain rejected.
- Firewall setup failure must leave the egress UID blocked for both address families.
- Tunnel/VPC creation failure and test failure must not leave orphaned Cloudflare resources.

---

### Task 1: Close the nonce replay boundary

**Files:**
- Modify: `worker/official-page-egress/src/nonce-store.mjs`
- Test: `worker/test/official_page_egress_server.test.mjs`

**Interfaces:**
- Preserve `createNonceStore(filePath, clock)` and `consume(nonce, now)`.
- Preserve fail-closed durable journal behavior.

- [x] **Step 1: Add the regression test first.** Use a fixed clock; sign a request with timestamp `now + 30_000`; accept it once; advance the server clock by `60_000`; assert the identical request returns HTTP 409, not 200.
- [x] **Step 2: Run the all-worker test stage first and confirm the new regression test fails for the expected replay-window reason.** The CI matrix runs this suite on Node 22 before the standalone Node 26 service suite.
- [x] **Step 3: Increase nonce retention to exceed the full `2 * MAX_CLOCK_SKEW_MS` acceptance window with a 30-second safety margin.**
- [x] **Step 4: Re-run the standalone egress service tests and confirm the boundary replay remains rejected and the existing restart/corrupt-store tests still pass.**
- [x] **Step 5: Commit the isolated fix.** Commit: `c2333a9ecb79bc2794672f0c1b864f9a76535e31`.

**Task 1 evidence:** The regression test failed before the fix with `200 !== 409`; after the fix, the full Income Research Worker validation workflow passed, including the Node.js 26 standalone egress suite, firewall/live-script validation, Worker type-check, isolated D1 migrations, and Wrangler dry-run. The strict-review job also passed.

### Task 2: Replace static HMAC/Access trust with exact Worker OIDC

**Files:**
- Modify: `worker/official-page-egress/src/server.mjs`
- Modify: `worker/official-page-egress/package.json`
- Modify: `worker/test/official_page_egress_server.test.mjs`
- Modify: `.github/workflows/income-research-validation.yml`

**Interfaces:**
- Add `createWorkerOidcVerifier({ issuer, audience, workerId, fetchImpl, clockTolerance })`, returning an async token verifier.
- Add `createPinnedJwksFetcher({ issuer, fetchPinned })`, restricted to the exact account JWKS URL, GET only, bounded JSON, and no redirects.
- Require `iss`, `aud`, `sub`, and `exp`; validate `nbf` when present; require `execution=deployed`; pin the accepted signing algorithm to ES256.
- Preserve the JSON request schema but add a cryptographically random per-request nonce consumed before egress.
- Use `jose@6.3.1`; fetch rotating JWKS through the pinned HTTPS transport from Task 3.

- [x] **Step 1: Add tests for valid deployed staging identity and invalid issuer, audience, subject, Preview execution, expiry, not-before, algorithm, pinned JWKS URL, and replay nonce.**
- [x] **Step 2: Run the Node 26 tests in CI and confirm the new authentication and replay-retention cases fail before implementation.**
- [x] **Step 3: Implement `createWorkerOidcVerifier` with pinned JWKS retrieval, exact issuer/audience/subject, ES256-only verification, deployed-execution enforcement, and nonce consumption; remove static HMAC and Access-token trust from the Node service.**
- [x] **Step 4: Lock `jose@6.3.1` with registry integrity, use `npm ci`, run `npm audit`, and pass the complete standalone egress suite.**
- [x] **Step 5: Commit the OIDC boundary.** Final task commit: `3095208ad880ff71aa5c9bc09710ae03f5f185ca`.

**Task 2 evidence:** The new tests first failed because the server still required HMAC and the nonce journal retained only 90 seconds. After implementation, PR validation run `51597200113` passed strict review, Worker tests, Workerd tests, Node.js 26 OIDC/egress tests, `npm ci`, `npm audit`, firewall/script validation, Worker type-check, isolated D1 migrations, and Wrangler dry-run. The production reader remained disabled.

### Task 3: Pin DNS-over-HTTPS and JWKS transport

**Files:**
- Modify: `worker/official-page-egress/src/dns-policy.mjs`
- Modify: `worker/official-page-egress/src/pinned-fetch.mjs`
- Modify: `worker/official-page-egress/deploy/install-firewall.sh`
- Modify: `worker/test/official_page_pinned_fetch.test.mjs`
- Modify: `worker/test/official_page_egress_firewall.test.mjs`

**Interfaces:**
- Replace `dns.promises.Resolver` with DNS wire-format DoH (`application/dns-message`, POST) using fixed bootstrap addresses `1.1.1.1` and `1.0.0.1`, TLS SNI `cloudflare-dns.com`, and certificate verification.
- Resolve complete A and AAAA answer RRsets, follow bounded CNAME chains, ignore non-answer-section records, and reject malformed, truncated, ambiguous, or non-public answers.
- Keep the actual page socket pinned to exactly one validated IP per request hop, with original-host SNI and certificate verification.
- Add a bounded JSON/JWKS transport that uses the same pinned HTTPS socket path; retry the second bootstrap only for selected transient network errors.

- [x] **Step 1: Add tests for DoH bootstrap pinning, TLS verification, malformed/truncated DNS answers, mixed RRsets, DNS timeout/cancellation, CNAME handling, retry policy, and JWKS host pinning.**
- [x] **Step 2: Run CI and confirm the new tests fail before the transport is implemented.**
- [x] **Step 3: Implement RFC 1035 wire-format pinned DoH and pinned JWKS retrieval.**
- [x] **Step 4: Remove UDP/TCP 53 firewall permits and stale DNS overrides; allow only HTTPS after public-IP validation.**
- [x] **Step 5: Run the complete Node 26 egress suite and firewall script tests.**
- [x] **Step 6: Commit the pinned resolver transport.**

**Task 3 evidence:** The full validation run `51600133903` passed strict review, all Worker tests, Workerd integration, Node.js 26 DoH/egress tests, `npm audit`, firewall checks, Worker type-check, isolated D1 migrations, and Wrangler dry-run. The earlier failure was the expected firewall regression: port 53 and the stale resolver override were still present. Both were removed before the passing run.

### Task 4: Require mutual TLS between the VPC Service and Node origin

**Files:**
- Modify: `worker/official-page-egress/src/server.mjs`
- Modify: `worker/official-page-egress/deploy/jarvis-official-page-egress.service`
- Modify: `worker/official-page-egress/deploy/README.md`
- Test: `worker/official-page-egress/oidc-auth.spec.mjs` or a dedicated TLS test file

**Interfaces:**
- Replace the loopback HTTP server with an HTTPS server on `127.0.0.1:8787`.
- Load an ephemeral origin certificate/key and a separate client-CA trust bundle through systemd credentials.
- Require `requestCert: true`, `rejectUnauthorized: true`, TLS 1.2+, and the expected client certificate identity.
- Configure the VPC Service with the origin CA, client certificate, and `cert_verification_mode: "verify_full"`; Worker fetches `https://localhost` through the VPC binding.
- Keep OIDC checks in place; mTLS is an additional transport gate, not a replacement.

- [x] **Step 1: Add tests for missing client certificate, untrusted client CA, wrong client identity, wrong server CA, and hostname mismatch.**
- [x] **Step 2: Run Node 26 TLS tests; all negative cases fail closed and the trusted mTLS client succeeds.**
- [x] **Step 3: Implement HTTPS+mTLS server startup, systemd credential loading, loopback-only binding, and remove the production plaintext HTTP path.**
- [ ] **Step 4: Add an automated VPC Service configuration test proving `verify_full`, the origin CA reference, and the client certificate reference when Task 5 creates the staging Worker/service.**
- [x] **Step 5: Commit the mTLS boundary.**

**Task 4 evidence:** The full validation run `51600133903` passed the Node.js 26 TLS suite, including trusted client success, missing/untrusted client certificate rejection, wrong client fingerprint rejection, wrong origin CA rejection, and hostname mismatch rejection. Production server startup now fails without HTTPS+mTLS credentials; HTTP is available only through an explicit non-production test override.

### Task 5: Create a separate staging Worker

**Files:**
- Create: `worker/official-page-egress-staging/wrangler.toml`
- Create: `worker/official-page-egress-staging/src/index.ts`
- Create: `worker/test/official_page_egress_staging_worker.test.mjs`

**Interfaces:**
- Worker name: `jarvis-official-page-egress-staging`.
- VPC binding: `PRIVATE_EGRESS`.
- OIDC binding: `EGRESS_OIDC`, audience `jarvis-official-page-egress-staging`.
- Staging test endpoint: `POST /qualify/read`, protected by a staging-only bearer secret.
- The Worker may call only the configured VPC Service and must not expose a general-purpose proxy endpoint.

- [ ] **Step 1: Add tests proving no production bindings are declared, bearer auth is mandatory, only the single read route is accepted, and the Worker obtains an OIDC token before calling the private service.**
- [ ] **Step 2: Run Worker tests and confirm the new staging Worker tests fail because the isolated Worker does not yet exist.**
- [ ] **Step 3: Implement the dedicated Worker and minimal Wrangler configuration.**
- [ ] **Step 4: Type-check and dry-run the staging Worker configuration with a generated temporary VPC service ID; inspect the bindings list for absence of production resources.**
- [ ] **Step 5: Commit the isolated staging Worker.**

### Task 6: Add ephemeral live qualification and cleanup

**Files:**
- Create: `.github/workflows/official-page-egress-staging.yml`
- Create: `worker/official-page-egress-staging/scripts/live-qualification.mjs`
- Modify: `worker/official-page-egress/deploy/README.md`

**Interfaces:**
- Trigger: manual-only `workflow_dispatch`; never production deploy.
- Preflight Cloudflare API permissions before creating any resource.
- Create one temporary remotely managed Tunnel and one VPC Service targeting the loopback hostname `localhost` and HTTPS port 8787, with `verify_full`, a temporary origin CA, and a temporary mTLS client certificate.
- Start the Node 26 service and Cloudflare Tunnel connector on the ephemeral runner; install firewall before service start.
- Deploy only the dedicated staging Worker with the temporary VPC service ID and staging bearer secret.
- Run all required positive and negative qualification cases.
- In an unconditional cleanup step, delete the temporary staging Worker, VPC Service, Tunnel, and both uploaded certificate resources; redact all credentials and tokens from logs.

- [ ] **Step 1: Add a dry-run/preflight test for API permissions, unique resource naming, and unconditional cleanup behavior.**
- [ ] **Step 2: Run CI validation and confirm the new workflow checks fail until the staging harness is implemented.**
- [ ] **Step 3: Implement the manual-only workflow and full live test matrix.**
- [ ] **Step 4: Run the workflow only after code review and only against temporary staging resources; capture redacted evidence.**
- [ ] **Step 5: Verify resource cleanup by listing VPC services and tunnels after the workflow.**
- [ ] **Step 6: Commit the qualification harness.**

## Final Verification

- Run the complete Worker test suite.
- Run the complete standalone Node.js 26 egress suite.
- Run firewall tests and shell syntax checks.
- Run both Worker type-check and deployment dry-run.
- Run strict diff review and independently inspect all changed files.
- Verify production reader remains false and no production resources were modified.
- Do not merge or deploy production.
