# Browser Egress and Workers AI Cancellation Qualification

## Current safe default

Arbitrary public-page reading is disabled by default.

The Worker requires the exact environment value:

`BROWSER_PUBLIC_EGRESS_ISOLATION_QUALIFIED=true`

before either the `/v1/web-agent` browser route or the official-page reader used by income source verification can open an arbitrary public URL. The checked-in Wrangler default is `false`. Do not change that default as part of an ordinary release or CI cleanup.

Google public search remains a separate, restricted capability. Its Browser Run session has a fixed hostname allowlist and request interception; extracted result URLs are data only and are not opened by that search session.

## Why hostname allowlists are insufficient

Cloudflare Browser Run guardrails constrain hostnames. They do not provide a documented guarantee that a hostname's resolved destination IP is public, nor do they pin a DNS answer from validation through connection. A public DNS name can be rebound or can return different A/AAAA answers over time. A URL parser, suffix denylist, final-URL check, or one-time DNS lookup therefore cannot establish a private-IP egress boundary.

Browser Run's outbound Worker routing is not a substitute for this control: the documented `outboundByHost` mechanism is for HTTP requests, while arbitrary page navigation is HTTPS. Requests routed through that mechanism are not covered by Browser Run session guardrails. Do not claim that an HTTP outbound worker protects HTTPS page navigation.

The current exact-host Browser Run guardrails and per-request interception are defense in depth only. They reduce the set of permitted destination hostnames and reject cross-host redirects/subresources, but they do not resolve the DNS-rebinding problem.

## Requirements before enabling arbitrary page reading

An independent network-layer control must be implemented and qualified outside this application-level hostname policy. It must enforce the destination address at the actual connection boundary, after DNS resolution and for every connection, redirect, navigation and subresource. A validation-time DNS lookup followed by an ordinary browser connection is insufficient.

The control must reject non-public destinations across both address families, including at minimum:

- IPv4 loopback, private, link-local, carrier-grade NAT, multicast, limited/directed broadcast, reserved and other special-use ranges, including cloud metadata endpoints.
- IPv6 loopback, unspecified, unique-local, link-local, multicast, IPv4-mapped IPv6, and special-use/reserved ranges.
- Mixed or alternate textual IP forms, and DNS names whose A or AAAA answers include any prohibited destination.

It must prevent DNS time-of-check/time-of-use gaps: the IP address that is checked must be the address actually used for the socket connection. All browser-originated network protocols and connection paths must be inside the same enforcement boundary. Any traffic path that cannot be proven to obey the policy must fail closed.

The egress test plan must run in an isolated environment with packet-level or equivalent connection-boundary evidence. It must cover:

1. Public A and AAAA answers, dual-stack hosts, and mixed public/private answer sets.
2. DNS rebinding across repeated resolutions and between initial navigation and a later connection.
3. Redirect chains and page-generated subresources, including a same-host name whose DNS answer changes.
4. IPv4/IPv6 alternate encodings, mapped addresses, metadata endpoints, and all special-use ranges.
5. WebSocket and other browser network paths in addition to ordinary HTTPS navigation.
6. Evidence that no packet/connection reaches a prohibited destination, and that failure/timeout of the enforcement component blocks the page read.

The evidence must identify the tested policy version, environment, DNS fixtures, destination addresses, observed connection outcomes, and the exact Worker revision. A passing hostname-policy unit test or a successful public-page read is not this evidence.

Only after an independently reviewed qualification report is accepted should an operator set `BROWSER_PUBLIC_EGRESS_ISOLATION_QUALIFIED=true` in the intended environment. Keep the source default false. Do not turn this flag on in shared or production environments from a code change alone.

## Workers AI cancellation

The gateway now passes the incoming request's `AbortSignal` to the third `options` argument of `env.AI.run()`. Cloudflare's current Workers Types define `AiOptions.signal?: AbortSignal`; CI checks that JARVIS forwards the exact signal and that abort does not enter the next provider fallback.

That contract test proves application-side propagation and fallback suppression. It does not prove that a live Cloudflare inference has physically stopped, that billing has ceased, or that the platform cancels every model execution immediately. The `WORKERS_AI_ENABLED` Wrangler default therefore remains `false`.

Before enabling Workers AI in a live environment, use an isolated staging binding and a deliberately long-running request. Cancel the client request, record the platform-observed abort/termination outcome and duration, prove that no later provider fallback begins, and reconcile request/billing telemetry where Cloudflare exposes it. Retain the exact Worker revision and test evidence. If the platform does not confirm cancellation, keep this fallback disabled; post-hoc result discard is not equivalent to stopping inference.

## Operational boundary

These are qualification requirements, not evidence that the egress network control or live inference cancellation has already been qualified. Do not deploy, release, access production data, or enable either feature as part of a code-only CI pass.