# JARVIS Worker Egress Hardening Design

Date: 2026-12-24

## Intent

Make the free-first Cloudflare Worker official-page reader internally consistent, bounded, and operable without claiming resolver-pinned TLS behavior. Keep reading disabled until a separately reviewed staging qualification is completed.

## Goals

- Reject the complete set of special-purpose IPv4/IPv6 ranges represented by the current IANA registries, including globally reachable special-purpose allocations that were missing from the mirrored policy.
- Keep the Node reference policy, Worker policy, host-firewall deny rules, and tests synchronized.
- Replace the compile-time permanent false gate with an explicit runtime qualification variable whose default is false.
- Preserve strict HTTPS, same-host redirects, A/AAAA validation, bounded content, and Cloudflare's deployed Fetch private/internal destination protections.
- State the architecture's actual security boundary accurately: preflight DNS classification plus Cloudflare edge connection-time protections, not caller-controlled IP pinning.

## Non-goals

- Do not enable the reader, deploy a Worker, change Cloudflare secrets, create paid infrastructure, or install an APK.
- Do not claim the Worker path pins TLS sockets to DNS answers.
- Do not remove the dedicated Node implementation; it remains a separately gated future option.

## Approaches

1. Keep the current hardcoded false flag and only improve documentation. Rejected: reading would remain impossible even after successful qualification.
2. Use a strict runtime opt-in flag defaulting to false, strengthen policy parity, and keep deployment/live qualification as a separate gate. Selected: this makes the code operable after evidence exists without silently enabling it.
3. Move immediately to the dedicated Linux/Tunnel architecture. Deferred: the current Cloudflare account has no Access app or Tunnel configured, and this path is not the approved free-first architecture.

## Security contract

- The Worker rejects IP literals, unsafe URL forms, unsafe or empty A/AAAA answer sets, cross-host redirects, unsupported content types, compressed responses, and bodies above 1 MiB.
- Cloudflare's deployed global Fetch independently blocks direct IP literals and fetch destinations resolving to private, loopback, link-local, broadcast, and internal Cloudflare address ranges.
- The DNS preflight rejects IANA special-purpose ranges in addition to the platform checks, but it does not pin the subsequent Fetch connection to the preflight answer.
- Cloudflare's documented connection-time protections cover private, loopback, link-local, broadcast, and internal Cloudflare destination classes; they are not a complete IANA special-purpose registry filter. A DNS change between preflight and connection to a globally reachable special-purpose address remains a residual risk in this mode.
- The implementation must never describe this mode as resolver-pinned or claim that it eliminates every DNS-rebinding scenario. Strict resolver pinning requires the separately qualified dedicated-host path.
- `OFFICIAL_PAGE_READER_EGRESS_QUALIFIED` must be exactly `"true"` to permit reading. The committed Wrangler default is `"false"`.
- Actual deployed negative qualification remains required before changing the production flag.

## Validation

- Add regression tests before implementation and observe them fail for the missing behavior.
- Run the complete Worker test suite and type-check/deploy-bundle CI.
- Keep live Cloudflare negative testing as an explicit deployment gate; local fixtures cannot prove deployed edge enforcement.
