# JARVIS Qwen local-model evaluation and integration plan

## Candidate under evaluation

- Base model: `Qwen/Qwen2.5-0.5B-Instruct`
- Quantized Android candidate: `Qwen/Qwen2.5-0.5B-Instruct-GGUF`, Q4_K_M
- License reported by the public model cards: Apache-2.0; re-check the exact artifact card and files at evaluation time.
- Intended role if it passes: bounded local fallback for short text reasoning, summarization, and planning assistance. It is not an authority for permissions, approvals, tool execution, or verified facts.

## Evaluation stages

1. Transformers benchmark in Colab checks baseline instruction following and reasoning.
2. The optional GGUF pass loads the Q4_K_M artifact through llama.cpp and runs the identical six synthetic JARVIS prompts.
3. Review every answer manually. The notebook's keyword/JSON checks are triage signals, not model-quality scores.
4. Compare task outputs, latency, tokens/sec, peak memory, and failure behavior. Colab results are not a proxy for the Redmi's CPU, memory bandwidth, thermal envelope, or Android process limits.
5. Only after a satisfactory lab result, build a pinned llama.cpp Android runtime for `arm64-v8a`, run the exact quantized artifact on the Redmi Note 13 4G, and record cold-load time, warm TTFT, decode tokens/sec, peak process RSS, battery/thermal behavior, and background/foreground recovery.

## Runtime choice

The repository currently defines `LocalAiProvider` and `AiRouter`, but the app uses `UnavailableLocalAiProvider`; there is no functioning local inference backend wired into the Android app yet.

For this GGUF candidate, use the upstream llama.cpp Android Kotlin example/API as the initial runtime reference. Pin an upstream commit and build configuration; do not use an unpinned binary downloaded at runtime. Keep the model file in app-private storage, verify its SHA-256 before loading, and require explicit user-initiated download/import and storage-budget checks. Do not execute model-repository custom code.

Runtime reference: https://github.com/ggml-org/llama.cpp/tree/master/examples/llama.android

## Shared JARVIS intelligence integration

The local model must remain a provider behind the existing central router, not a new agent or separate JARVIS:

- It receives the same bounded, redacted task context and output contract as online providers.
- It cannot call Android APIs, tools, browser, host dispatch, or account actions directly.
- Structured output is parsed and schema-validated by the central intelligence layer.
- Self-improvement, capability-growth, and specialist-execution engines retain their existing authorization, evidence, and verification gates.
- Owner approval remains a deterministic app/Worker policy check, never a natural-language model decision.
- Online fallback, cancellation, timeout, empty output, and local-model-not-ready behavior remain covered by `AiRouter` tests.
- A local answer is labeled as local and is not considered validated merely because inference completed.

## Current decision

**Not approved for runtime adoption yet.** The Colab benchmark has not been executed by the user in this session, and no Redmi inference/thermal/memory measurement exists. Keep `UnavailableLocalAiProvider` and current routing behavior unchanged until all gates pass and the owner approves the integration.
