# JARVIS Local Intelligence Core — Design

Date: 2026-12-19
Status: implementation authorized by project owner

## Goal

Give the existing autonomous JARVIS one provider-independent intelligence path with a genuine on-device model option. This is not a replacement assistant or a separate app/version. The same central router must serve ordinary chat and the existing autonomous self-improvement, capability-growth, and specialist-execution workflows.

## Architecture

- **Central router:** one provider-neutral entry point. AUTO prefers a ready local model, then uses the owned JARVIS gateway as a fallback. OFFLINE_ONLY never contacts the network. ONLINE_ONLY explicitly uses the gateway.
- **Local runtime:** Google LiteRT-LM Android Kotlin runtime, CPU-first. Keep Engine and Conversation lifecycle serialized on a dedicated executor; initialize off the UI thread; close deterministically.
- **Model lifecycle:** model stored in app-private files, never bundled in the APK. Validate source, byte length, and SHA-256 before marking READY. Download is explicit user action, resumable where supported, and constrained by available storage. No automatic multi-GB download.
- **Existing autonomous engines:** preserve their mission ledger, approval boundaries, sandbox, provenance, validation, rollback and owner authorization. Route their model requests through the same central router; model output is a proposal, not authority to execute privileged actions.
- **Fallback:** the Cloudflare gateway remains optional. In airplane mode, OFFLINE_ONLY must fail clearly if the local model is absent; it must never silently try the network.

## Compatibility and safety

- Project currently uses Kotlin 2.2.20 and Android Gradle Plugin 8.13.0. Select a LiteRT-LM release whose published Kotlin metadata is compatible; do not blindly use latest.release.
- Start CPU-only. GPU/NPU is a later measured optimization.
- Do not include model weights in the APK or enable paid cloud services.
- Do not deploy, install, release, or merge without separate owner authorization.
- No self-modification, capability promotion, external communication, payment, or privileged phone action is authorized solely by generated model text.

## Acceptance criteria

1. Router tests prove local-first AUTO when a local model is READY.
2. Router tests prove online fallback only when local is unavailable or local inference fails, with cancellation propagated.
3. OFFLINE_ONLY never invokes the gateway.
4. Main chat uses the central router rather than calling the gateway directly.
5. The LiteRT-LM adapter validates model files, initializes off-main-thread, serializes inference, and closes resources.
6. Existing three-engine authorization and integration tests remain green.
7. A later device qualification proves a real response in airplane mode on the Redmi Note 13 4G and records model hash, latency, memory, and thermal behavior. Until then, do not claim offline inference works.
