# JARVIS Local Intelligence Core — Implementation Plan

Date: 2026-12-19

## Phase 1 — Central routing (first deliverable)
- [ ] Change AUTO routing to prefer local when READY; preserve explicit ONLINE_ONLY and OFFLINE_ONLY behavior.
- [ ] Add regression tests for local-first, online fallback on unavailable local model, local failure fallback, cancellation, and no network in OFFLINE_ONLY.
- [ ] Add a provider-neutral chat orchestration entry point and migrate the existing MainActivity chat/research synthesis calls from direct AiGatewayClient usage.
- [ ] Preserve conversation history, section context, capability-assessment handling, and all three autonomous-engine approval boundaries.

## Phase 2 — LiteRT-LM adapter
- [ ] Verify a stable LiteRT-LM Android artifact and Kotlin metadata compatibility with Kotlin 2.2.20.
- [ ] Add runtime behind an adapter, with a single-thread executor owning Engine/Conversation.
- [ ] Add lifecycle tests around missing/invalid model, initialization, serialized inference, cancellation, and close.
- [ ] CPU backend only initially; no GPU native libraries until device qualification.

## Phase 3 — Safe model lifecycle
- [ ] Define a signed/pinned model manifest with canonical source, expected size, SHA-256, model format, and license metadata.
- [ ] Add explicit download action to app-private storage; verify digest and size before READY.
- [ ] Enforce free-space and configured storage caps; never auto-download model weights or bundle them in APK.
- [ ] Add tests for interrupted downloads, digest mismatch, path traversal, and insufficient storage.

## Phase 4 — Connect the autonomous JARVIS
- [ ] Route self-improvement research/planning, capability-growth proposals, and specialist reasoning through the shared router.
- [ ] Keep tools, sandbox, approval gates, provenance, test evidence, and rollback independent from model choice.
- [ ] Add integration tests showing local provider selection reaches each engine without weakening authorization.

## Phase 5 — Device qualification
- [ ] Build and run tests in CI; no merge or release.
- [ ] Install only after separate approval.
- [ ] On the Redmi Note 13 4G, run a real prompt in airplane mode and record model SHA, latency, peak memory, thermal state, and battery impact.
- [ ] Only after passing, mark the local provider as device-qualified.
