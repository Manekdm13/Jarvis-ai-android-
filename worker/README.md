# JARVIS online AI gateway

This Cloudflare Worker keeps provider API keys off the Android APK and GitHub. Chat, read-only browser research, TTS, and food-calculation POST routes require replay-protected P-256 signatures from an enrolled Android Keystore key. Requests are rate-limited by both edge-observed IP and paired-device identity. Only the health GET endpoints are public.

## Current provider routing

The provider order is task-aware and direct-to-provider. JARVIS calls each provider's official API directly; no model aggregator or broker is in the routing path. Providers without credentials are skipped. Optional providers that may consume paid quota are also disabled unless explicitly enabled:

- General chat: Gemini → Groq → Workers AI (only when `WORKERS_AI_ENABLED=true`) → Grok (only when `GROK_ENABLED=true`).
- Technical/coding prompts: Groq → Gemini → Workers AI (only when enabled) → Grok (only when enabled).
- Grok requires both `GROK_API_KEY` and `GROK_ENABLED=true`; it is disabled by default.
- Workers AI requires the `AI` binding and `WORKERS_AI_ENABLED=true`; it is disabled by default to prevent unexpected usage or overage charges.

Current default model identifiers are configured in `wrangler.toml`:

- Gemini: `gemini-3.5-flash-lite` (Worker secret: `JARVIS_AI_KEY`; `GEMINI_API_KEY` is also accepted as an alias).
- Groq: `openai/gpt-oss-20b` (optional Worker secret: `GROQ_API_KEY`).
- Cloudflare Workers AI: `@cf/zai-org/glm-4.7-flash` using the `AI` binding. This is an optional fallback; it is disabled by default.
- xAI Grok: `grok-4.7` through the xAI Responses API (Worker secret: `GROK_API_KEY`; optional model override: `GROK_MODEL`). This provider may incur xAI API charges and is not a free-tier guarantee.

Provider availability, rate limits, quotas, and pricing depend on the provider account and can change. Check each provider's current dashboard before relying on a free quota or enabling a provider that may incur charges.

**Important:** Cloudflare Workers AI is still an online service. It is not an offline/on-device fallback. JARVIS does not yet include a local language model.


## Gemini provider setup

Configure `JARVIS_AI_KEY` as a Cloudflare Worker secret through the authenticated Wrangler CLI session. Never paste provider keys into the Android app, GitHub, or ChatGPT. The app does not contain provider credentials.

## Android device authentication and pairing

The chat, read-only browser, TTS and food-calculation POST endpoints require a signature from the Android installation's P-256 key stored in Android Keystore. The private key never leaves the phone. The Worker checks the enrolled device, active paired public key, a 60-second timestamp window, a request-body hash and a one-time nonce. Requests are rate-limited first by edge-observed IP and then by paired device. A shared bearer token is not used by the Android app.

Pairing requires an administrator-enrolled device identity and a short-lived, single-use challenge created through the authorized bootstrap flow. The Android app stores its P-256 private key in Android Keystore and submits only the public key. Dedicated-host pairing must use a distinct host identity and credential; never reuse the Redmi device identity or a Termux credential for the production host. Do not send pairing codes or device credentials in chat or commit them to Git. If a device is revoked, its paired Android key is rejected; re-enrollment requires an authorized owner-controlled recovery.

The public `/v1/health` endpoint reports configuration only and does not authorize gateway operations. CORS is not an authentication control.

## Optional provider secrets

Only configure providers you intend to use:

```sh
npx wrangler secret put GROQ_API_KEY
npx wrangler secret put GROK_API_KEY
```

The model names can be overridden using the corresponding non-secret variables in `wrangler.toml`: `GEMINI_MODEL`, `GROQ_MODEL`, `GROK_MODEL`, and `WORKERS_AI_MODEL`. The explicit enable flags `GROK_ENABLED` and `WORKERS_AI_ENABLED` default to `false`; setting either to `true` opts into that provider. The Cloudflare `AI` binding is declared in `wrangler.toml`; it does not require an API key in the Android app. Cloudflare's Workers AI Free plan currently includes 10,000 neurons per day; usage beyond that on a Paid plan is billable. Keep Workers AI disabled unless that usage is explicitly approved. See [Cloudflare Workers AI pricing](https://developers.cloudflare.com/workers-ai/platform/pricing/).

## Cloudflare Browser Run web research (default)

The paired-device-authenticated `POST /v1/web-agent` endpoint uses Cloudflare Browser Run through the Worker `BROWSER` binding. Browser execution stays inside the Cloudflare account; no external browser-agent broker is used. The current fallback is deliberately **read-only**: it opens a public HTTPS website, extracts its title, readable text, and links, then uses the configured JARVIS model provider to answer the user's research goal. It does not click buttons, submit forms, sign in, purchase items, or change website data.

Every Browser Run session is started with server-side `guardrails`: Google research is limited to Google hostnames and Cloudflare's maintained common-CDN set; a requested source page is limited to the exact target hostname, its subdomains, and the common-CDN set. The Worker also validates URLs before launch and intercepts each navigation, redirect, and page subresource, continuing only permitted HTTPS/443 requests. Local/private IP literals, local/special-use hostnames, wildcard DNS aliases commonly used to resolve to private IPs, embedded credentials, plaintext HTTP, and nonstandard ports are rejected.

These controls are layered defenses, not a claim that hostname parsing by itself prevents DNS rebinding. Production qualification must verify the Browser Run platform's private-IP egress behavior and the deployed session guardrails. If the runtime cannot enforce these guardrails, the browser reader must fail closed.

The binding is configured in `wrangler.toml`:

```toml
[browser]
binding = "BROWSER"
```

The Worker uses `@cloudflare/puppeteer` to connect to Browser Run. Cloudflare documents Browser Run's free included usage and paid overage; check the [current Browser Run pricing](https://developers.cloudflare.com/browser-run/pricing/) before increasing usage. See the [Cloudflare Browser Run integration guide](https://developers.cloudflare.com/browser-run/) for limits and setup.

Health reports `providers.cloudflare_browser` as a boolean binding-availability flag. It does not expose credentials. Chat, browser, TTS and food-calculation POST routes require a fresh P-256 signature from an Android Keystore key paired to an enrolled device. The Worker verifies the signature, a 60-second timestamp window, device revocation state and a one-time nonce before applying a per-device rate limit. Health remains public and reports configuration only.

## Security and limits

- Protected POST routes require paired-device signatures; no shared app bearer token or provider secret is embedded in the APK.
- Pairing requires an already-enrolled device, a one-time high-entropy code, and an Android Keystore P-256 public key. Revocation is enforced by the enrolled device and app-key records.
- The edge limiter is keyed by paired device; TTS and food-calculation handlers also retain endpoint-specific limits.
- Provider API keys remain Cloudflare Worker secrets and are never sent to Android.
- Protected POST routes are authenticated with P-256 device signatures, timestamp freshness and nonce replay protection; both IP and device rate limits are applied.
- The health endpoint reveals configuration status only, never secret values.
- Phone actions remain local to Android and require user-visible approval. The Worker cannot operate the phone.
- Treat conversation content sent to an online model as data leaving the device. Do not send passwords, OTPs, authentication tokens, or other secrets.

## API

The health endpoints are public and configuration-only. Protected POST routes require the Android device-signature headers; a shared bearer Authorization header is not used for chat.

`GET /health` and `GET /v1/health` return gateway status and boolean provider configuration flags.

`POST /v1/chat` accepts a JSON body only after the paired-device signature is verified:

```json
{ "message": "Hello JARVIS", "history": "Recent local conversation text" }
```

Successful responses include `reply`, `provider`, `model`, and the routing strategy. The route is device-authenticated and rate-limited by IP and device. If all configured providers fail, the Worker returns a provider error summary without exposing API key values.


## Device bridge rollout

The dedicated-host task broker is implemented and tested, but a production host, root-owned host service, immutable guest image, observer identity, host-specific device credential, and independent host qualification are still required. Keep execution disabled until the [dedicated-host runbook](../sandbox/firecracker_host/DEDICATED_HOST_RUNBOOK.md) is completed and the production host passes its acceptance suite. Do not fall back to Termux or a GitHub-hosted runner for source-code execution.


## Business research delivery

The `business.research.deliver` tool searches public business websites, reads bounded official-page excerpts, and returns source-linked lead candidates plus an import-ready CSV. Its status is `research_candidates_unverified`: a person must review business identity, relevance, contact details, and outreach permissions before use. If D1 artifact storage is available, the CSV is stored with a short-lived high-entropy bearer download link under `GET /v1/artifacts/{id}?token=...`.

This is a read-only research workflow. It does not contact leads, send messages, publish service listings, create marketplace accounts, submit proposals, accept orders, deliver work, or move money. The income readiness report remains false until the separate Google Sheets integration, authenticated owner principal, independent source/artifact qualification, and other required marketplace capabilities are actually qualified.

