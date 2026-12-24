> **Superseded on 2026-12-24 for the initial release.** This plan is retained as a future dedicated-host reference only. The active plan is `docs/superpowers/plans/2026-12-24-worker-egress-hardening.md`. Do not execute this plan for the initial free-first Worker deployment.

# Resolver-Pinned Official Page Egress Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a private, authenticated HTTPS egress service that validates complete DNS answer sets and pins outbound TLS connections to validated public IP addresses, while keeping JARVIS's page reader disabled until live qualification.

**Architecture:** A standalone Node.js 26 Active LTS service runs on a hardened Linux host behind private Cloudflare Tunnel/Access ingress. The Cloudflare Worker signs bounded requests and consumes bounded HTML responses. The service manually handles same-host redirects and pins every HTTPS socket to an address from a fully validated A/AAAA RRset.

**Tech Stack:** Node.js 26 built-ins (dns/promises, https, crypto, net, http), Cloudflare Worker TypeScript, Docker, Linux nftables, Node test runner.

**Spec:** `docs/superpowers/specs/2026-12-23-resolver-pinned-official-page-egress-design.md`

## Global Constraints

- HTTPS only, default port 443, exact hostname redirects only.
- Validate every A and AAAA answer; any unsafe answer rejects the entire RRset.
- Pin socket lookup to a validated IP; preserve TLS SNI and default certificate verification.
- No automatic redirects, no keep-alive, no request headers/cookies forwarded.
- Max response body 1 MiB; max redirects 3; connection timeout 4 seconds; total request timeout 12 seconds.
- HMAC-SHA256 with timestamp window 30 seconds, body digest, cryptographic nonce, and replay protection.
- The host firewall denies all outbound traffic except configured DNS resolvers and TCP 443.
- The official-page reader remains disabled until live deployment and negative qualification.
- No deployment, production secret changes, merge, release, or APK installation.

## Review Focus

- DNS changes between validation and connect: assert the socket lookup returns only the validated IP and never calls the system resolver again.
- A mixed public/private A/AAAA RRset: assert the entire request is rejected.
- Redirect to another hostname or private IP: assert no second connection is made.
- TLS certificate mismatch: assert the connection fails with verification enabled.
- Replay or altered body/signature: assert authentication fails before DNS or socket activity.

---

### Task 1: DNS and address policy

**Files:**
- Create: `worker/official-page-egress/src/ip-policy.mjs`
- Create: `worker/official-page-egress/src/dns-policy.mjs`
- Test: `worker/test/official_page_egress_policy.test.mjs`

**Interfaces:**
- `isPublicAddress(address: string): boolean`
- `resolveValidatedAddresses(hostname: string, resolver = dns.promises): Promise<Array<{address: string; family: 4 | 6}>>`
- Reject malformed, empty, mixed, or special-purpose answer sets.

- [ ] Write tests for ordinary global IPv4/IPv6, private/reserved/documentation/transition ranges, malformed inputs, empty sets, mixed A/AAAA sets, and DNS resolver errors.
- [ ] Run `node --test test/official_page_egress_policy.test.mjs` from `worker`; confirm expected failures.
- [ ] Implement strict IPv4/IPv6 parsing and IANA special-purpose deny ranges.
- [ ] Run the policy tests; require all pass.

### Task 2: Pinned HTTPS transport

**Files:**
- Create: `worker/official-page-egress/src/pinned-fetch.mjs`
- Test: `worker/test/official_page_pinned_fetch.test.mjs`

**Interfaces:**
- `fetchPinnedHttps(url: URL, options): Promise<{statusCode: number; headers: IncomingHttpHeaders; body: Buffer; finalUrl: string}>`
- Use a custom lookup callback that returns one address from the validated RRset; preserve `servername: url.hostname`, `rejectUnauthorized: true`, and TLS 1.2+.
- Process redirect statuses manually, re-resolve each hop, and require exact original hostname.

- [ ] Write tests for pinned lookup, explicit SNI, certificate verification, cross-host redirects, redirect loops, redirect count, timeouts, response byte caps, content type, and no keep-alive.
- [ ] Run the tests and confirm expected failures.
- [ ] Implement bounded HTTPS transport and redirect loop.
- [ ] Run focused tests and the complete Worker test suite.

### Task 3: Authenticated proxy API

**Files:**
- Create: `worker/official-page-egress/src/server.mjs`
- Create: `worker/official-page-egress/package.json`
- Create: `worker/official-page-egress/deploy/jarvis-official-page-egress.service`
- Test: `worker/test/official_page_egress_server.test.mjs`

**Interfaces:**
- `POST /v1/read` accepts a bounded JSON body containing only `url`.
- `GET /healthz` returns readiness only; it does not expose configuration or secrets.
- Verify HMAC, timestamp, nonce, body digest, and replay cache before resolving DNS.
- Return only bounded HTML/XHTML/plain text and minimal metadata.

- [ ] Write tests for valid/invalid HMAC, stale timestamps, nonce replay, oversized request, malformed JSON, method/path rejection, concurrency cap, and redacted errors.
- [ ] Verify tests fail before implementation.
- [ ] Implement the API and non-root systemd service.
- [ ] Run all egress service tests.

### Task 4: Worker integration and fail-closed behavior

**Files:**
- Modify: `worker/src/index.ts`
- Modify: `worker/src/official_page_network_policy.ts`
- Modify: `worker/test/official_page_network_policy.test.mjs`
- Modify: `worker/test/gateway.test.mjs`
- Modify: `worker/package.json`

**Interfaces:**
- Add Worker variables `OFFICIAL_PAGE_EGRESS_URL` and `OFFICIAL_PAGE_EGRESS_ALLOWED_HOST`; require the endpoint URL hostname to match the separately configured canonical allow-host before sending credentials.
- Add Worker secrets `OFFICIAL_PAGE_EGRESS_HMAC_SECRET`, `OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID`, and `OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET`.
- Sign requests using Web Crypto HMAC-SHA256 and call the configured private service with `redirect: "error"`.
- Parse only bounded HTML; strip script/style/noscript/svg content and return existing `{finalUrl,httpStatus,title,text}` shape.
- Keep `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED = false`.

- [ ] Add tests for missing binding/config, invalid signature construction, response bounds, timeout, non-2xx, and disabled reader.
- [ ] Run tests and verify the intended failures.
- [ ] Integrate the proxy client and safe text extraction.
- [ ] Run `npm test` and `npm run typecheck` from `worker`.

### Task 5: Host hardening, deployment guide, and live qualification

**Files:**
- Create: `worker/official-page-egress/deploy/jarvis-official-page-egress-firewall.service`
- Create: `worker/official-page-egress/deploy/install-firewall.sh`
- Create: `worker/official-page-egress/deploy/README.md`
- Create: `worker/official-page-egress/scripts/live-qualification.mjs`
- Modify: `.github/workflows/worker-validation.yml` (exact workflow path to be confirmed from repository tree)

- [ ] Bind the service to loopback only and add a Cloudflare Tunnel/Access private ingress guide.
- [ ] Add per-UID host firewall rules allowing DNS only to configured resolvers and TCP 443 only to public destinations; default-deny all other egress.
- [ ] Add live positive/negative qualification steps for deployed infrastructure.
- [ ] Add CI for service tests, Docker build, and static config checks.
- [ ] Run full relevant CI and inspect every failure before claiming readiness.

## Completion gates

The code can be merged only after static/unit/integration CI and independent review pass. The page reader cannot be enabled until a real host is provisioned, firewall and private ingress are verified, live negative tests pass, and the Worker has the production URL and secret configured. Deployment and secret changes require a separate explicit approval.
