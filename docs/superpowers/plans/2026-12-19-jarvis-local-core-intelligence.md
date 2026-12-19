# Implementation Plan: JARVIS Local Core Intelligence

Date: 2026-12-19
Branch: feat/jarvis-local-core-intelligence-litertlm-20261219
Base: PR #309 head 9a0920c12b8d923f1ab3a01017b633dd51f72bbb

## 1. Establish compatibility and tests
- [ ] Confirm Gradle wrapper, Android Gradle Plugin, Kotlin, Compose compiler, and LiteRT-LM artifact compatibility.
- [ ] Add router tests that encode local-first AUTO and explicit remote-research policy before changing routing.
- [ ] Add adapter lifecycle and model-store integrity tests using fakes/temp files.
- [ ] Run focused tests and capture expected failures.

## 2. Connect central intelligence to the existing chat path
- [ ] Define a prompt/context contract carrying conversation history and specialist section.
- [ ] Adapt the existing Cloudflare chat/reply client to OnlineAiProvider without changing existing gateway payload semantics.
- [ ] Route ordinary chat through AiRouter; preserve capability assessment handling and approval text.
- [ ] Add provider provenance to conversation/task metadata without leaking secrets.
- [ ] Keep research browser execution separate; route only evidence synthesis through the router with an explicit online/tool policy.

## 3. Add LiteRT-LM local runtime
- [ ] Pin a compatible LiteRT-LM Android release and compatible Kotlin toolchain.
- [ ] Implement a serialized, lifecycle-safe LocalAiProvider with CPU backend and background initialization.
- [ ] Stream generated tokens into the existing response flow; close conversation and engine on replacement/shutdown.
- [ ] Ensure model-not-ready behavior is explicit and no offline-only request can reach the gateway.

## 4. Add safe model lifecycle
- [ ] Define a signed/pinned model manifest (source repository, exact revision/file, expected byte length, SHA-256, license metadata).
- [ ] Add explicit download initiation, Wi-Fi/size confirmation, progress, cancellation, resume, and atomic finalization.
- [ ] Keep model under app-private files; enforce a conservative storage cap and reject path traversal.
- [ ] Do not download any model automatically or bundle it in the APK.

## 5. Preserve the autonomous JARVIS engines
- [ ] Trace self-improvement, capability-growth, and specialist-execution reasoning entry points.
- [ ] Integrate shared intelligence at reasoning/synthesis boundaries only; do not bypass sandbox, attestation, owner approval, or execution permission checks.
- [ ] Add integration tests showing the same router can support all three engines and provider provenance is recorded.
- [ ] Keep external browser/tool adapters available only when the mission policy explicitly needs them.

## 6. Verify and report
- [ ] Run focused JVM tests, Android debug build, emulator smoke, Worker typecheck/tests, and three-engine integration.
- [ ] Review full diff for secrets, unbounded context, hidden network fallback, and permission bypass.
- [ ] Do not merge, deploy, install, or release without separate authorization.
- [ ] Record actual Redmi Note 13 4G offline inference results when device access is available; until then mark device validation pending.