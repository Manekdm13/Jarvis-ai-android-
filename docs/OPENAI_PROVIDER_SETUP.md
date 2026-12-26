# OpenAI provider for JARVIS

## What the connection is

JARVIS's Cloudflare Worker can call the OpenAI Responses API for advanced reasoning. The Android app communicates only with its own authenticated HTTPS gateway. The OpenAI API key stays on the Worker and is never embedded in the APK, Android preferences, source code, chat, or GitHub commits.

This connects JARVIS to an OpenAI API model; it does **not** attach JARVIS to a live ChatGPT conversation or reuse a ChatGPT subscription's chat-session context.

## Configuration

1. Create a project-scoped API key in the OpenAI API Platform. Use a restricted key and a project spend limit appropriate to the JARVIS workload.
2. Add the key to the intended Cloudflare Worker environment as the secret `OPENAI_API_KEY`.
3. Optionally set `OPENAI_MODEL` to an API model enabled for that OpenAI project. The repository's default is `gpt-6.2-sol`, the lower-cost model recommended for most API workflows. Set `OPENAI_MODEL=gpt-6.3-astra` only when the owner explicitly chooses the higher-cost flagship for demanding work.
4. Deploy the Worker only after the relevant owner approval and staging qualification.
5. Verify that the public `/v1/health` response reports `providers.openai: true`, then send a signed request from the paired Android application and verify the provider/model result. Health status exposes no secret or prompt text.

The key must be entered directly into Cloudflare's secret interface or an authorized secret-management workflow. Never paste it into ChatGPT, Android Settings, a repository file, CI logs or a pull request.

## Routing and cost control

- Technical/code/debugging requests prefer OpenAI when the key is configured. The default model is GPT-6.2 Sol; GPT-6.3 Astra is an explicit owner-configured upgrade.
- General chat keeps the free-first provider order and can fall back to OpenAI.
- Provider health is tracked by model-and-secret fingerprint; authentication failures disable that configuration until its secret or model changes, while rate limits and transient failures receive bounded cooldowns.
- OpenAI is optional. Without a configured key, JARVIS uses its other available providers.
- Requests use the Responses API with bounded output size and `store: false`. Patch mode requests a strict JSON schema response.

## Billing and privacy

OpenAI API usage is billed separately from ChatGPT subscriptions. Usage cost depends on the configured model and tokens. Review API pricing and project spend limits before enabling the key. Do not enable automatic recharges unless the owner explicitly decides to.

No online request is sent in Offline-only mode. The local model remains independently available subject to device memory and model installation.
