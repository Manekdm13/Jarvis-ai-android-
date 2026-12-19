# JARVIS online AI gateway

This Cloudflare Worker keeps provider API keys off the Android APK and GitHub. Android sends chat text over HTTPS; the current chat and read-only browser routes are public, IP-rate-limited endpoints. Per-device authentication and abuse-resistant quotas remain production-readiness blockers.

## Current provider routing

The provider order is task-aware and direct-to-provider. JARVIS calls each provider official API directly; no model aggregator or broker is in the routing path. Unconfigured providers are skipped, and the Worker tries the remaining configured providers in order:

- General chat: Gemini → Groq → Cloudflare Workers AI → Grok.
- Technical/coding prompts: Groq → Gemini → Cloudflare Workers AI → Grok.
- Grok is a final fallback only; it is attempted only when earlier configured providers fail and `GROK_API_KEY` is present.

Current default model identifiers are configured in `wrangler.toml`:

- Gemini: `gemini-3.1-flash-lite` (Worker secret: `JARVIS_AI_KEY`; `GEMINI_API_KEY` is also accepted as an alias).
- Groq: `openai/gpt-oss-20b` (optional Worker secret: `GROQ_API_KEY`).
- Cloudflare Workers AI: `@cf/meta/llama-3.1-8b-instruct` using the `AI` binding.
- xAI Grok: `grok-4.7` through the xAI Responses API (Worker secret: `GROK_API_KEY`; optional model override: `GROK_MODEL`). This provider may incur xAI API charges and is not a free-tier guarantee.

Provider availability, rate limits, quotas, and pricing depend on the provider account and can change. Check each provider's current dashboard before relying on a free quota or enabling a provider that may incur charges.

**Important:** Cloudflare Workers AI is still an online service. It is not an offline/on-device fallback. JARVIS does not yet include a local language model.


## Gemini provider setup

Configure `JARVIS_AI_KEY` as a Cloudflare Worker secret through the authenticated Wrangler CLI session. Never paste provider keys into the Android app, GitHub, or ChatGPT. The app does not contain provider credentials.

## Android device authentication and pairing

The chat, read-only browser, TTS and food-calculation POST endpoints require a signature from the Android installation's P-256 key stored in Android Keystore. The private key never leaves the phone. The Worker checks the enrolled device, active paired public key, a 60-second timestamp window, a request-body hash and a one-time nonce. Requests are rate-limited first by edge-observed IP and then by paired device. A shared bearer token is not used by the Android app.

Pairing requires an already-enrolled Termux device and its device-scoped credential. On the enrolled Termux environment, run:

```sh
python scripts/jarvis_termux_agent.py --pairing-code
```

Enter the displayed one-time code in JARVIS Android settings within five minutes. The code is single-use. Do not send the code or device credential in chat or commit it to Git. If a device is revoked, its paired Android key is rejected; re-enrollment requires an authorized owner-controlled recovery.

The public `/v1/health` endpoint reports configuration only and does not authorize gateway operations. CORS is not an authentication control.

## Optional provider secrets

Only configure providers you intend to use:

```sh
npx wrangler secret put GROQ_API_KEY
npx wrangler secret put GROK_API_KEY
```

The model names can be overridden using the corresponding non-secret variables in `wrangler.toml`: `GEMINI_MODEL`, `GROQ_MODEL`, and `WORKERS_AI_MODEL`. The Cloudflare `AI` binding is declared in `wrangler.toml`; it does not require an API key in the Android app.

## Cloudflare Browser Run web research (default)

The public, IP-rate-limited `POST /v1/web-agent` endpoint uses Cloudflare Browser Run through the Worker `BROWSER` binding. Browser execution stays inside the Cloudflare account; no external browser-agent broker is used. The current fallback is deliberately **read-only**: it opens a public website, extracts its title, readable text, and links, then uses the configured JARVIS model provider to answer the user's research goal. It does not click buttons, submit forms, sign in, purchase items, or change website data.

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
- The Worker rate-limits public chat/browser requests by Cloudflare-observed client IP using `CHAT_LIMITER` and checks request size.
- The health endpoint reveals configuration status only, never secret values.
- Phone actions remain local to Android and require user-visible approval. The Worker cannot operate the phone.
- Treat conversation content sent to an online model as data leaving the device. Do not send passwords, OTPs, authentication tokens, or other secrets.

## API

**Production warning:** these public endpoints are not suitable for unrestricted production exposure until device authentication and stronger abuse controls are implemented.


`GET /health` returns gateway status and boolean provider configuration flags.

`POST /v1/chat` accepts a JSON body and currently does not require an Authorization header:

```json
{ "message": "Hello JARVIS", "history": "Recent local conversation text" }
```

Successful responses include `reply`, `provider`, `model`, and the routing strategy. The route is IP-rate-limited. If all configured providers fail, the Worker returns a provider error summary without exposing API key values.


## Device bridge rollout

The authenticated Termux device queue is intentionally not enabled in production by this README's basic setup steps. Before deploying the device-scoped authentication and D1 task queue, follow the approval-gated [device bridge production rollout runbook](../docs/DEVICE_BRIDGE_PRODUCTION_ROLLOUT.md). It includes the live D1 migration preflight, backup, legacy-device re-enrollment, and harmless diagnostics smoke test.
