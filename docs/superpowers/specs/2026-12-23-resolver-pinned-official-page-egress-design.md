> **Superseded on 2026-12-24 for the initial release.** This document describes the deferred dedicated-host resolver-pinned architecture. The active initial architecture is `docs/superpowers/specs/2026-12-24-worker-egress-hardening-design.md`. Do not provision the Node host, domain, Tunnel, or Access app as part of the free-first initial path.

# Resolver-Pinned Official Page Egress Design

Date: 2026-12-23

## Intent

Enable JARVIS to read public HTTPS source pages without allowing a hostile or rebinding DNS name to reach private, loopback, link-local, reserved, or internal destinations. The current Browser Run reader remains disabled because hostname allowlists do not pin the network destination.

## Goals

- Resolve complete A and AAAA answer sets and fail closed on empty, malformed, mixed, or special-purpose answers.
- Pin each HTTPS socket to one validated address while preserving the original hostname as TLS SNI and certificate-verification identity.
- Re-resolve and revalidate each redirect hop; keep redirects on the exact original hostname and HTTPS port 443.
- Bound request size, response size, headers, redirect count, concurrency, connection time, and total time.
- Authenticate Worker-to-egress requests with a rotating secret, timestamp, body digest, nonce, and HMAC; reject replay.
- Pin the credential-bearing Worker egress endpoint to a separately configured canonical hostname before sending HMAC or Cloudflare Access headers; reject URL/host mismatches.
- Expose the service only through a private Cloudflare Tunnel/Access path; no public unauthenticated proxy endpoint.
- Keep official-page reading disabled until a deployed service passes live negative qualification.

## Non-goals

- General-purpose HTTP/SOCKS proxying, arbitrary ports, POST/PUT to origins, cookies, origin credentials, browser subresource loading, or cross-host redirects.
- Automatically creating or paying for a VM, domain, Cloudflare Tunnel, or paid plan.
- Enabling the reader, deploying the Worker, or changing production DNS/secrets in this change.

## Approaches

1. Cloudflare Browser Run hostname guardrails only. Rejected: they do not pin DNS answers or prevent a host from resolving to an internal address.
2. Cloudflare Container with direct internet egress. Rejected for production: Cloudflare documents that enabling internet permits other outbound connections, while disabling it blocks the raw TCP path needed for IP-pinned TLS.
3. Standalone Node egress service on a hardened Linux host, with outbound firewall rules and a private authenticated ingress path. Selected: Node can resolve all A/AAAA answers, validate them, pin a socket to one validated IP, and use TLS with the original hostname. A host firewall can enforce the service's network boundary independently of application code.

## Architecture

- The Cloudflare Worker validates the source URL, signs a bounded request with HMAC-SHA256, and calls the configured private egress endpoint.
- The Node service verifies timestamp, nonce, body hash, HMAC, and request schema. It accepts only HTTPS port 443 and exact-host redirects.
- The service resolves A and AAAA records, requires at least one answer, and rejects the entire RRset if any answer is non-global or malformed.
- For each connection, a custom Node lookup callback returns only a previously validated IP. The HTTPS request retains the original URL hostname, explicit SNI, and default certificate/hostname verification. Keep-alive is disabled so a later request cannot reuse a connection established under stale DNS.
- Redirects are processed manually with a fresh DNS validation and new pinned connection at every hop.
- The host firewall matches the dedicated `jarvis-egress` Unix user, allows DNS only to 1.1.1.1 and 1.0.0.1, allows TCP 443 only to public destinations, explicitly denies special-purpose ranges, and drops all other egress. Ingress is private via Cloudflare Tunnel/Access and authenticated again with HMAC.
- Responses are identity-encoded, restricted to HTML/XHTML/plain text, capped at 1 MiB, and time-bounded. No cookies, authorization headers, or arbitrary request headers are forwarded.
- The Worker extracts readable title/body text from the bounded response and returns the same response shape as the existing reader.

## Security requirements

- Reject IP-literal hosts, credentials, non-HTTPS schemes, non-default ports, localhost/internal suffixes, malformed hostnames, and cross-host redirects.
- Address policy must be based on maintained IANA special-purpose ranges, not a permissive hostname test. IPv4-mapped IPv6, transition, ULA, link-local, multicast, documentation, benchmarking, shared, and reserved ranges are rejected.
- The socket's lookup callback must return the validated address without performing a second DNS lookup. TLS certificate validation remains enabled and uses the original hostname.
- A connection failure may retry only another address from the same already-validated RRset; it must never trigger a fresh unvalidated lookup.
- All errors fail closed. No automatic redirect following by Node, no response decompression, no unbounded buffering, and no request-body forwarding.
- Logs contain request IDs, hostnames, timings, byte counts, and outcome categories only; never secrets, full query strings, response bodies, or user content.

## Deployment and qualification gates

- Provide systemd units, a per-UID IPv4/IPv6 firewall installer, and a Cloudflare Tunnel/Access deployment guide.
- Add deterministic unit/integration tests for mixed DNS, empty RRsets, IPv4/IPv6 special ranges, rebinding between redirects, pinned lookup behavior, TLS hostname verification, replayed HMAC, invalid signatures, oversized bodies/headers, timeout, redirect loops, cross-host redirects, and concurrency caps.
- Add a live qualification script that exercises a controlled public test origin and negative destinations through the deployed endpoint.
- Keep `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED` false until the service is deployed behind the private ingress, the firewall is verified, and live negative tests pass.
- No merge, deployment, release, APK installation, or production secret changes are authorized by this design.

## Constraints and operational cost

The service requires a separately managed Linux host and private ingress. The host provider, domain/tunnel ownership, and budget are not currently confirmed. No infrastructure will be provisioned or billed from this change. The repository deliverable is deployable source, tests, configuration templates, and qualification tooling; production enablement remains gated on a real host and live evidence.
