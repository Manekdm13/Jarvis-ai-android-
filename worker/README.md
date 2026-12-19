# JARVIS online AI gateway

This is JARVIS's first-party gateway control plane, implemented as a Cloudflare Worker that JARVIS owns and controls. It keeps provider API keys and the app's shared gateway token off the Android APK and GitHub. Android sends chat text over HTTPS; the Worker authenticates the app, applies rate limits, selects models by task, and routes requests across configured online providers. Provider companies supply models; JARVIS owns the routing, policy, fallback, and observability layer.

## Current provider routing

The provider order is task-aware. Unconfigured providers are skipped. Complex requests can use two independent reviewers and a separate chair; if that council cannot complete, the ordinary fallback path continues without repeating providers already attempted during the same request. This avoids duplicate quota consumption when a provider returns an authentication error, rate limit, timeout, or service failure. The Worker tries remaining configured providers in order:

- General chat: Gemini → Groq → Cloudflare Workers AI → OpenRouter → Grok.
- Technical/coding prompts: Groq → OpenRouter → Gemini → Cloudflare Workers AI → Grok.
- Grok is a final fallback only; it is attempted only when earlier configured providers fail and `GROK_API_KEY` is present.

Current default model identifiers are configured in `wrangler.toml`:

- Gemini: `gemini-3.1-flash-lite` (Worker secret: `JARVIS_AI_KEY`; `GEMINI_API_KEY` is also accepted as an alias).
- Groq: `openai/gpt-oss-20b` (optional Worker secret: `GROQ_API_KEY`).
- OpenRouter: `openrouter/free` (optional Worker secret: `OPENROUTER_API_KEY`).
- Cloudflare Workers AI: `@cf/zai-org/glm-4.7-flash` using the `AI` binding (multilingual reasoning, coding and multi-turn tool calling); disabled by default until explicitly opted in with `WORKERS_AI_ENABLED = "true"` after checking account billing.
- xAI Grok: `grok-4.7` through the xAI Responses API (Worker secret: `GROK_API_KEY`; optional model override: `GROK_MODEL`). This provider may incur xAI API charges and is not a free-tier guarantee.

Provider availability, rate limits, quotas, and pricing depend on the provider account and can change. Check each provider's current dashboard before relying on a free quota or enabling a provider that may incur charges.

**Workers AI cost guard:** Cloudflare's Free plan includes 10,000 Neurons per day at no charge; on the Free plan, requests stop when that allowance is exceeded. On the Workers Paid plan, usage above the same daily allowance is billed at $0.011 per 1,000 Neurons. JARVIS therefore keeps Workers AI disabled by default in `wrangler.toml`. Do not set `WORKERS_AI_ENABLED = "true"` until the account's plan and billing mode have been checked and the owner has approved use. This opt-in is a configuration guard, not a usage meter or hard spend cap.

**Important:** Cloudflare Workers AI is still an online service. It is not an offline/on-device fallback. JARVIS does not yet include a local language model.


## JARVIS-owned gateway roadmap

The Worker is the JARVIS-owned routing/control plane; model inference is currently supplied by external providers. The roadmap keeps those responsibilities separate:

1. **Request-level resilience (implemented in this branch):** task-aware routing, bounded provider timeouts, provider failover, and no duplicate provider calls when a multi-model council falls back within the same request.
2. **Provider health and cooldowns (implemented in this branch):** persist provider status in the existing D1 database. A 401/403 disables that provider until its credential or model fingerprint changes; 429 uses a bounded cooldown; transient failures use exponential cooldown capped at five minutes. Successful inference resets the provider state. If D1 is temporarily unavailable, the Worker degrades to per-isolate memory rather than blocking chat.
3. **Operational observability (implemented in this branch):** authenticated `GET /v1/provider-health` reports provider state, last error class, latency, and cooldown expiry. It never returns credentials, prompts, response bodies, or configuration fingerprints.
4. **Three-engine routing:** use one gateway contract for self-improvement, capability growth, and specialist execution, with task-specific model policies and approval boundaries.
5. **Offline continuity:** add a separately packaged on-device model and a durable task queue. Cloudflare Workers AI is not an offline model and must not be described as one.

No production provider secret, account quota, Worker deployment, or paid provider is changed by this roadmap. Enable a provider only after its credentials, current terms, quotas, and possible charges are verified.

## Provider health operations

The Worker uses the existing `DEVICE_DB` D1 binding for the `gateway_provider_health` table. Before deploying a version that includes this feature, apply the new migration from the `worker` directory using the existing Wrangler D1 database configuration:

```sh
npx wrangler d1 migrations apply jarvis-device-bridge --remote
```

This is a production database mutation and must be reviewed and authorized before running it. Do not apply the migration as part of ordinary CI or local tests.

After the migration and Worker version are deployed, call `GET /v1/provider-health` with the JARVIS bearer token (the endpoint rejects requests without a valid bearer token). The response contains only provider status, error class, latency, and cooldown expiry. A status of `unknown` means no inference result has yet been recorded for the current model/credential configuration; it does not mean the provider has been live-tested.

A 401/403 provider response disables that provider until its model or credential changes. A 429 applies a 60-second cooldown; transient failures use bounded exponential cooldown. Successful inference clears failure state. D1 outages degrade to isolate-local memory and are explicitly reported as such by the endpoint.

## First connection: Gemini

1. In Google AI Studio, create or copy your Gemini API key. Never paste it into the Android app, GitHub, or ChatGPT.
2. From the repository's `worker` directory, install dependencies and authenticate Wrangler:
   ```sh
   npm install
   npx wrangler login
   ```
3. Add the Gemini key as a Cloudflare Worker secret:
   ```sh
   npx wrangler secret put JARVIS_AI_KEY
   ```
   Paste the key only into the secure Wrangler prompt. The Worker also accepts the standard name `GEMINI_API_KEY`; if you already saved the key under that name, you do not need to add it again.
4. Generate a separate random app token of at least 32 characters:
   ```sh
   node -e "console.log(require('node:crypto').randomBytes(32).toString('hex'))"
   ```
   Save it privately. Add it to the Worker:
   ```sh
   npx wrangler secret put JARVIS_APP_TOKEN
   ```
   Enter the same generated app token in JARVIS's **Private gateway access token** field. Never reuse the Gemini API key as this token.
5. Deploy the Worker:
   ```sh
   npx wrangler deploy
   ```
6. Open `https://YOUR-WORKER.workers.dev/health`. Expect `ok: true`, `providers.gemini: true`, and `authenticationConfigured: true`. These are configuration flags only; the endpoint never returns secret values.
7. In JARVIS, enter the Worker base URL and generated app token. The Android client appends `/v1/chat` automatically. Send a short test message.

## Optional provider secrets

Only configure providers you intend to use:

```sh
npx wrangler secret put GROQ_API_KEY
npx wrangler secret put OPENROUTER_API_KEY
npx wrangler secret put GROK_API_KEY
```

The model names can be overridden using the corresponding non-secret variables in `wrangler.toml`: `GEMINI_MODEL`, `GROQ_MODEL`, `OPENROUTER_MODEL`, and `WORKERS_AI_MODEL`. The Cloudflare `AI` binding is declared in `wrangler.toml`; it does not require an API key in the Android app.

## Cloudflare Browser Run web research (default)

The authenticated `POST /v1/web-agent` endpoint uses Cloudflare Browser Run when the Worker has its `BROWSER` binding. This avoids a separate TinyFish API key and keeps browser execution inside the Cloudflare account. The current fallback is deliberately **read-only**: it opens a public website, extracts its title, readable text, and links, then uses the configured JARVIS model provider to answer the user's research goal. It does not click buttons, submit forms, sign in, purchase items, or change website data.

The binding is configured in `wrangler.toml`:

```toml
[browser]
binding = "BROWSER"
```

The Worker uses `@cloudflare/puppeteer` to connect to Browser Run. Cloudflare documents Browser Run's free included usage and paid overage; check the [current Browser Run pricing](https://developers.cloudflare.com/browser-run/pricing/) before increasing usage. See the [Cloudflare Browser Run integration guide](https://developers.cloudflare.com/browser-run/) for limits and setup.

Health reports `providers.cloudflare_browser` as a boolean binding-availability flag. It does not expose credentials. The endpoint continues to require the same JARVIS bearer token and rate limiter as chat.

## Optional TinyFish browser automation (legacy fallback)

JARVIS exposes an authenticated browser-agent endpoint through the same Cloudflare Worker. The Android app sends a starting URL and a user-written task; the Worker forwards it to TinyFish. The TinyFish API key is never included in the APK or returned to the app.

1. Create or copy a TinyFish API key from the TinyFish API keys page.
2. Add it to the Cloudflare Worker as a secret (from the `worker` directory):
   ```sh
   npx wrangler secret put TINYFISH_API_KEY
   ```
3. Deploy the Worker after adding the secret:
   ```sh
   npx wrangler deploy
   ```
4. Open JARVIS → **TinyFish Web Agent**, enter a starting website URL and a clear task, then run it. The result is added to the conversation.

API: `POST /v1/web-agent`, authenticated with the same `Authorization: Bearer YOUR_JARVIS_APP_TOKEN` header as chat. JSON body:

```json
{ "url": "https://example.com", "goal": "Summarize the public pricing plans. Do not purchase anything." }
```

The Worker calls TinyFish's synchronous automation endpoint and returns the provider result. Browser-agent steps are metered against the TinyFish wallet (current account rates are shown in the TinyFish dashboard; the connected account currently reports $0.016 per step). Search/fetch may have different rates. Use specific, read-only goals when possible. Do not ask the agent to submit payments, purchase items, send messages, delete data, or change account/security settings without reviewing the exact action and obtaining fresh user confirmation.

The Worker health endpoint reports only whether the TinyFish secret is configured; it never exposes the key. If the secret is missing, `/v1/web-agent` returns HTTP 503 with setup guidance.

## Security and limits

- The Worker rejects chat requests without a matching bearer token of at least 32 characters.
- The app token is stored on Android using Android Keystore-backed AES-GCM encryption.
- Provider API keys remain Cloudflare Worker secrets and are never sent to Android.
- The Worker rate-limits authenticated chat requests using Cloudflare's `CHAT_LIMITER` binding and checks request size.
- The health endpoint reveals configuration status only, never secret values.
- Phone actions remain local to Android and require user-visible approval. The Worker cannot operate the phone.
- Treat conversation content sent to an online model as data leaving the device. Do not send passwords, OTPs, authentication tokens, or other secrets.

## API

`GET /health` returns gateway status and boolean provider/authentication configuration flags.

`POST /v1/chat` requires `Authorization: Bearer YOUR_JARVIS_APP_TOKEN` and a JSON body:

```json
{ "message": "Hello JARVIS", "history": "Recent local conversation text" }
```

Successful responses include `reply`, `provider`, `model`, and the routing strategy. Authentication failures return HTTP 401. If all configured providers fail, the Worker returns a provider error summary without exposing API key values.


## Device bridge rollout

The authenticated Termux device queue is intentionally not enabled in production by this README's basic setup steps. Before deploying the device-scoped authentication and D1 task queue, follow the approval-gated [device bridge production rollout runbook](../docs/DEVICE_BRIDGE_PRODUCTION_ROLLOUT.md). It includes the live D1 migration preflight, backup, legacy-device re-enrollment, and harmless diagnostics smoke test.
