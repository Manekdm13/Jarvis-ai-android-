# JARVIS Local Core Intelligence and Autonomous Engine Integration

Date: 2026-12-19
Status: Approved direction; implementation in progress

## Goal

Make the existing JARVIS one integrated autonomous assistant with a JARVIS-owned, provider-independent intelligence control plane and a genuine on-device language-model runtime. The local engine must support the existing autonomous self-improvement, capability-growth, and specialist-execution engines. This is not a replacement assistant or a separate product version.

## Architecture

- Central intelligence/router: the only application-level path for ordinary chat and supported AI synthesis. It owns mode selection, policy, context assembly, provider provenance, cancellation, and failover.
- Local inference: LiteRT-LM Android runtime, CPU backend first. A model is an external open-weight asset stored in app-private files, never bundled in the APK. Runtime lifecycle is serialized and initialized off the UI thread.
- Online adapters: existing Cloudflare gateway remains an optional online provider. It is not the owner of JARVIS state or routing policy.
- Autonomous engines: self-improvement, capability growth, and specialist execution remain the existing durable, approval-gated systems. Their reasoning/synthesis should use the same central intelligence interface; execution and permissions remain in their existing dedicated components.
- Memory/context: preserve the existing encrypted conversation memory and relevant mission/task ledgers. The router receives bounded conversation context, active specialist section, and user profile; do not send secrets or unbounded history to the local or remote model.

## Routing policy

- OFFLINE_ONLY: local model only; never contact online services.
- ONLINE_ONLY: online provider only.
- AUTO: prefer local inference when a validated model is ready; use online only when local is unavailable or an explicit task policy requires remote research/tools. Never silently turn a local-only request into a network call.
- Cancellation is propagated, not treated as provider failure.
- Return provider provenance so the UI and mission ledger can distinguish local and online output.
- Tool execution, browser research, phone actions, capability promotion, deployment, purchases, submissions, and other side effects retain their existing permission/approval boundaries. A model response alone cannot authorize an action.

## Runtime and model

- Use the current LiteRT-LM Android Kotlin API, pinned to a tested release; do not use the deprecated MediaPipe LLM Inference API.
- Current app uses Kotlin 2.2.20 and AGP 8.13.0. Select a LiteRT-LM release compatible with the compiler and update Kotlin/AGP only as required and validated by CI.
- CPU backend first. GPU is a later opt-in benchmark, not an assumed capability.
- Initial candidate: a small text model such as Gemma 3 1B Instruct in LiteRT-LM format, subject to license, artifact provenance, SHA-256, device compatibility, and real Redmi Note 13 4G benchmark.
- Model downloads require explicit user action, visible size and Wi-Fi/storage guidance, integrity verification, resumable/atomic storage, and app-private storage. No automatic download or APK bundling.
- No model download, cloud deployment, APK installation, release, or merge is part of this implementation without separate authorization.

## Acceptance criteria

1. Ordinary JARVIS chat routes through the central router rather than calling the gateway directly.
2. Router unit tests prove local-first AUTO, strict OFFLINE_ONLY, ONLINE_ONLY, cancellation, error behavior, and provenance.
3. LiteRT-LM adapter initializes asynchronously, serializes engine/conversation access, streams output, and closes resources safely.
4. Model manager rejects unknown/untrusted artifacts, verifies SHA-256 and size, stores only in app-private files, and never auto-downloads.
5. Existing three-engine workflows retain approval gates and use the shared intelligence interface for reasoning/synthesis where appropriate.
6. CI passes Android build, unit tests, emulator smoke, Worker tests, and three-engine integration.
7. Device acceptance on the actual Redmi Note 13 4G proves inference in airplane mode and records model hash, latency, memory/thermal observations, and failure behavior. Until that test is run, offline inference is not claimed as working.

## Non-goals

- Training a foundation model from scratch on the phone.
- Removing online providers immediately.
- Replacing or deleting the autonomous JARVIS engines.
- Automatically promoting self-modifications or running privileged phone actions without approval.
- Deploying Workers, installing APKs, or merging PRs.