# Isolated resolver-pinned egress staging specification

**Date:** 2026-12-24
**Status:** Approved to implement as staging-only work; production activation is not approved.

## Goal

Build a genuinely isolated qualification path for JARVIS official-page egress that proves resolver-pinned HTTPS transport and rejects unauthorized or unsafe requests without touching production traffic, data, secrets, or bindings.

## Architecture

A dedicated Cloudflare Worker named `jarvis-official-page-egress-staging` calls one private Cloudflare Workers VPC Service. The VPC Service routes through a temporary Cloudflare Tunnel to a Node.js 26 Active LTS egress service bound only to loopback on an ephemeral GitHub-hosted Linux runner. The Worker obtains a short-lived Cloudflare OIDC token; the Node service validates its signature, issuer, audience, exact Worker subject, and deployed execution claim. The VPC Service also uses mutual TLS: Cloudflare verifies the Node origin against an ephemeral private CA with `verify_full` hostname validation and presents an ephemeral client certificate; Node requires and verifies that client certificate. OIDC authorizes the exact Worker, while mTLS proves the connection arrived through the configured VPC Service. The Node service uses DNS-over-HTTPS to a pinned Cloudflare resolver IP, validates the complete A/AAAA RRsets, pins the HTTPS socket to one validated address, and verifies TLS against the original hostname.

The initial qualification host is ephemeral CI infrastructure, not a permanent VM. A persistent dedicated VM may later run the same service and tunnel, but no paid VM, domain, or container is required for this staging slice.

## Non-negotiable boundaries

- Keep `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED="false"` in the production gateway.
- Do not deploy or modify `jarvis-ai-gateway` as part of this staging work.
- The staging Worker must have only its VPC Service and OIDC token bindings. It must not bind production D1, Workflows, Browser Rendering, AI, rate limits, or production secrets.
- Do not use Worker Preview as staging.
- The Node service must bind to `127.0.0.1` only and run as an unprivileged dedicated user.
- Apply a per-UID default-deny firewall before the service starts. Do not permit plaintext DNS; resolver traffic must use pinned HTTPS to Cloudflare DoH.
- No public listener on the Node host, no custom DNS record, and no public tunnel hostname. Use a Workers VPC Service bound to the temporary tunnel. The staging Worker may expose one temporary bearer-protected `workers.dev` qualification route for the manual CI run only; it must not expose a general proxy or custom-domain route.
- The OIDC verifier must require exact `iss`, `aud`, `sub=worker:<staging-worker-id>`, `execution=deployed`, valid `exp`, validate `nbf` when present, and allow only ES256.
- Keep nonce replay protection durable and fail-closed.
- No merge, production deployment, official-page reader activation, release, APK installation, or user-data access.

## Required qualification cases

1. Public HTTPS read succeeds and reports the exact original hostname.
2. Missing, invalid, expired, wrong-issuer, wrong-audience, wrong-subject, Preview, and unsupported-algorithm OIDC tokens are rejected before egress.
3. A duplicate request nonce is rejected, including at clock-skew boundaries and after service restart.
4. Private, loopback, link-local, shared, multicast, documentation, reserved, and mixed A/AAAA RRsets are rejected before socket creation.
5. DNS rebinding cannot change the actual socket destination after validation.
6. TLS hostname mismatch, untrusted certificate, and invalid TLS version fail closed.
7. Cross-host, HTTP, non-default-port, and private-address redirects are rejected before a second connection.
8. VPC mTLS rejects a missing or untrusted client certificate; Cloudflare rejects a wrong origin CA, hostname, or expired server certificate under `verify_full`.
9. Oversized, compressed, unsupported-media, slow-DNS, slow-connect, and client-disconnect cases fail closed within bounded time.
10. The Node listener is unreachable from public interfaces; the VPC Service is the only ingress route.
11. Tunnel health and VPC service health are checked; cleanup removes the ephemeral Worker, VPC Service, Tunnel, and uploaded certificate resources even on failure.

## Deployment and evidence

The live qualification workflow is manual-only and staging-only. It must preflight required Cloudflare API permissions before creating resources, use a unique temporary tunnel and VPC Service, deploy only the dedicated staging Worker, capture redacted test evidence, and clean up in an unconditional finalizer. If the current Cloudflare token lacks the required Tunnel Write, Connectivity Directory Admin, Workers Scripts/Secrets Write, or SSL and Certificates Write permissions, the workflow must stop before resource creation and report the missing permission. The workflow must generate separate ephemeral origin and client CAs, upload only the origin CA and client certificate/key to Cloudflare, and delete both certificate resources in cleanup. No credential values may appear in logs.

The workflow's ephemeral host is a qualification fixture. It does not qualify a persistent production host. Production remains disabled until a persistent host, firewall, ingress, OIDC identity, and all live negative cases are independently inspected.


## Qualification evidence matrix (2026-12-25)

The manual staging workflow now exercises these fixed live request cases through the deployed staging Worker, OIDC binding, VPC Service, and Node origin:

- Positive public HTTPS HTML read to `developers.cloudflare.com`.
- IPv4 loopback, localhost, plaintext HTTP, and non-default port.
- IPv6 loopback, link-local, ULA, documentation, and IPv4-mapped IPv6.
- IPv4 shared-use, documentation, multicast, and limited-broadcast addresses.
- Reserved `.internal` hostname.
- A tampered ES256 OIDC signature, which must be rejected before any page egress.

The cleanup finalizer additionally performs bounded post-deletion inventory reads for the exact run-scoped Worker, VPC Service, Tunnel, and both mTLS certificate resources. Any surviving resource or inventory-read failure makes cleanup fail and retains the recovery state.

**These cases do not complete the full acceptance matrix by themselves.** The following still require explicit live end-to-end evidence (unit tests or Workerd fixtures are not substitutes):

- Wrong issuer, audience, subject, Worker ID, Preview execution, expired/not-yet-valid OIDC claims, and unsupported signature algorithm.
- Duplicate request nonce and OIDC `jti` replay across calls and after service restart.
- Mixed A/AAAA RRsets and resolver rebinding while proving the actual socket remains pinned.
- TLS hostname/CA/protocol failures and mTLS missing/untrusted-client failures.
- Cross-host, HTTP, non-default-port, and private-address redirect attempts through the complete deployed VPC path.
- Oversized/compressed/unsupported responses, slow DNS/connect, timeouts, and client disconnects through live transport.
- Public-interface ingress denial and proof that only the VPC Service reaches the loopback origin.

Evidence must be reported by layer: unit tests, Workerd/local fixtures, live isolated Cloudflare staging, and persistent-host operational qualification. A passing layer must never be presented as proof of a stronger layer.

The ephemeral GitHub runner is a temporary qualification fixture only. It does not qualify a long-lived production host, restart/patch/monitoring policy, durable replay state across replacement, backups, or incident recovery. Production remains disabled until all relevant evidence is independently reviewed.
