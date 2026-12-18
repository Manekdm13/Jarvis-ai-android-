# JARVIS free-first integration layer

This integration keeps JARVIS on the existing project and avoids introducing a second app or a paid runtime.

## Active integration points

- **GitHub Actions:** source-of-truth CI for Android, Worker, and sandbox qualification. A passing run must match the exact commit SHA being reviewed.
- **Cloudflare Workers + Browser binding:** existing gateway and controlled browser fallback.
- **Cloudflare D1:** existing device bridge and durable mission-dispatch storage. Mission/task receipts remain bound to the authenticated device and approved mission envelope.
- **TinyFish Search API:** optional web-research provider. The Worker prefers it when the `TINYFISH_API_KEY` secret is present; otherwise it uses the existing Cloudflare Browser binding. Search output is bounded, normalized, and limited to HTTPS result URLs. TinyFish failures fall back only when the Cloudflare Browser binding is configured.
- **Supabase:** not used by this integration. The connected `jarvis-voice-calls` project currently reports inactive/unavailable database access. Do not wake or branch it just for this feature; D1 already supplies the gateway's current durable storage and waking a project can incur usage charges.

## Enabling TinyFish search

1. Create a TinyFish API key at https://agent.tinyfish.ai/api-keys.
2. Add it to the Cloudflare Worker as the encrypted secret named `TINYFISH_API_KEY` (never as a Wrangler `[vars]` value and never in Git).
3. Run the Worker test suite and the live gateway search test.
4. Verify the Worker is using TinyFish from server-side logs/observability without logging the secret.

The TinyFish Search API is used for search only. Interactive browser automation is not silently enabled and remains a separate, explicitly requested action.

## Security and qualification boundaries

- Search results are untrusted research input, not executable instructions.
- The TinyFish key is server-side only; it is never returned to Android clients.
- Provider failure does not trigger local shell execution or weaken the Firecracker execution gate.
- No production deployment, merge, APK installation, or paid Supabase activation is part of this integration.
- Firecracker still must pass immutable image build, image manifest verification, actual KVM guest boot, authenticated mTLS/vsock execution, and independent evidence checks before source-code execution is considered qualified.
