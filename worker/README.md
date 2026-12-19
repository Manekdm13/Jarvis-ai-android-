# JARVIS online AI gateway

This Cloudflare Worker keeps provider API keys and the app's shared gateway token off the Android APK and GitHub. Android sends chat text over HTTPS; the Worker authenticates the app, applies rate limits, and routes requests to configured online providers.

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
npx wrangler secret put GROK_API_KEY
```

The model names can be overridden using the corresponding non-secret variables in `wrangler.toml`: `GEMINI_MODEL`, `GROQ_MODEL`, and `WORKERS_AI_MODEL`. The Cloudflare `AI` binding is declared in `wrangler.toml`; it does not require an API key in the Android app.

## Cloudflare Browser Run web research (default)

The authenticated `POST /v1/web-agent` endpoint uses Cloudflare Browser Run through the Worker `BROWSER` binding. Browser execution stays inside the Cloudflare account; no external browser-agent broker is used. The current fallback is deliberately **read-only**: it opens a public website, extracts its title, readable text, and links, then uses the configured JARVIS model provider to answer the user's research goal. It does not click buttons, submit forms, sign in, purchase items, or change website data.

The binding is configured in `wrangler.toml`:

```toml
[browser]
binding = "BROWSER"
```

The Worker uses `@cloudflare/puppeteer` to connect to Browser Run. Cloudflare documents Browser Run's free included usage and paid overage; check the [current Browser Run pricing](https://developers.cloudflare.com/browser-run/pricing/) before increasing usage. See the [Cloudflare Browser Run integration guide](https://developers.cloudflare.com/browser-run/) for limits and setup.

Health reports `providers.cloudflare_browser` as a boolean binding-availability flag. It does not expose credentials. The endpoint continues to require the same JARVIS bearer token and rate limiter as chat.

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
