# Worker Egress Production Hardening Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Harden the approved free-first Worker egress path and make its qualification gate explicitly opt-in while keeping production reading disabled.

**Architecture:** Keep Worker global Fetch as the actual transport, use DNS-over-HTTPS preflight only as additional address classification, and rely on Cloudflare's deployed fetch protections for private/internal connection-time blocking. Synchronize IANA special-purpose exclusions in the Worker, Node reference service, and host firewall, and make qualification a default-off runtime variable.

**Tech Stack:** Cloudflare Workers TypeScript, Node.js 26, Node test runner, Wrangler TOML, iptables/ip6tables.

**Spec:** `docs/superpowers/specs/2026-12-24-worker-egress-hardening-design.md`

## Global Constraints

- Do not enable the official-page reader; the Wrangler default remains `"false"`.
- Do not deploy, rotate secrets, provision infrastructure, merge, release, or install an APK.
- Maximum source response remains 1 MiB; redirects remain capped at three and exact-host HTTPS only.
- Never claim socket-level IP pinning for Worker global Fetch.
- Keep the dedicated Node implementation as a future, separately qualified route.

## Review Focus

- Globally reachable but special-purpose IPv4 ranges must fail closed.
- IPv6 special-purpose allocations inside `2000::/3` must fail closed.
- Firewall CIDR denies must cover the same missing special-purpose ranges.
- Qualification values other than exact `"true"` must not enable reading.
- Default configuration must remain disabled even when the source code supports opt-in.
- Cloudflare's real deployed network behavior must not be inferred from mocked Workerd fixtures.

---

### Task 1: Synchronize special-purpose IP policy

**Files:**
- Modify: `worker/official-page-egress/src/ip-policy.mjs`
- Modify: `worker/src/official_page_network_policy.ts`
- Modify: `worker/official-page-egress/deploy/install-firewall.sh`
- Test: `worker/test/official_page_egress_policy.test.mjs`
- Test: `worker/test/official_page_network_policy.test.mjs`
- Test: `worker/test/official_page_egress_firewall.test.mjs`

**Interfaces:**
- Preserve `isPublicAddress(address: string): boolean`.
- Preserve `isPublicEgressAddress(value: string): boolean`.
- Preserve firewall behavior as per-UID default-deny.

- [ ] Add failing cases for `192.31.196.1`, `192.52.193.1`, `192.175.48.1`, and `2620:4f:8000::1` to both address policy test suites.
- [ ] Add failing assertions that the matching CIDRs appear in the IPv4/IPv6 firewall deny chains before allow rules.
- [ ] Run the focused policy and firewall tests and confirm they fail for the missing entries.
- [ ] Add the CIDRs to Node policy, Worker policy, and firewall rules.
- [ ] Run `npm test` from `worker` and require a clean pass.

### Task 2: Make qualification explicitly opt-in

**Files:**
- Modify: `worker/src/official_page_network_policy.ts`
- Modify: `worker/src/index.ts`
- Modify: `worker/src/official_page_worker_egress.ts`
- Modify: `worker/wrangler.toml`
- Test: `worker/test/official_page_network_policy.test.mjs`
- Test: `worker/test/official_page_worker_egress.test.mjs`

**Interfaces:**
- Add `isOfficialPageReaderEgressQualified(value: string | undefined): boolean`, returning true only for exact `"true"`.
- Add `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED?: string` to `Env`.
- Keep the Wrangler variable default set to `"false"`.

- [ ] Replace the old constant-only assertion with tests for undefined, false, uppercase, whitespace, and exact true.
- [ ] Add a configuration assertion that Wrangler keeps the flag false by default.
- [ ] Run the focused policy test and confirm the qualification helper is absent.
- [ ] Wire the runtime gate to the Env variable and add the false default to Wrangler vars.
- [ ] Add a failing 20 ms source-fetch deadline test and verify it remains pending without cancellation.
- [ ] Add a request-wide timeout (default 12 seconds, maximum 12 seconds) that aborts DNS-over-HTTPS and source fetches, propagating the parent cancellation signal.
- [ ] Ensure the initial gateway route uses only Worker global Fetch; the deferred Node/Tunnel client must not be selected by an environment override.
- [ ] Run `npm test`, `npm run typecheck`, and the non-deploying Wrangler bundle check.

### Task 3: Update the security and operations documentation

**Files:**
- Modify: `worker/official-page-egress/deploy/README.md`
- Modify: `docs/superpowers/specs/2026-12-23-resolver-pinned-official-page-egress-design.md`
- Modify: `docs/superpowers/plans/2026-12-23-resolver-pinned-official-page-egress.md`

- [ ] Document the selected Worker mode and its exact non-pinning security boundary.
- [ ] Document the exact qualification variable, its false default, and the evidence required before changing it.
- [ ] Mark dedicated-host setup as deferred, not required for the approved initial path.
- [ ] Verify all links, commands, variable names, and claims against current code and Cloudflare documentation.

## Completion gates

The branch is code-ready only when all focused and full Worker checks pass. The official-page reader remains disabled. Production qualification remains blocked until a real deployed Worker passes positive and negative tests for private IPv4/IPv6, direct IP literals, redirects, timeout, and response limits, with captured evidence. The Worker architecture does not pin sockets to preflight DNS answers: a rebinding change to a globally reachable special-purpose address remains a documented residual risk and must not be represented as eliminated. No production flag change or deployment is included in this plan.
