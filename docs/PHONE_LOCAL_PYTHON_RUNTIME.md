# Phone-local Python runtime

## Goal

JARVIS remains one Android application. The embedded Python interpreter is packaged inside the existing APK using Chaquopy; Termux is not required for everyday runtime use. The current implementation selects Python 3.13 and bundles the `arm64-v8a` ABI for the Redmi Note 13 4G target and `x86_64` for the CI emulator.

## Build prerequisites

- Android builds require a host Python 3.13 interpreter on PATH; Gradle is configured to use python3.13 explicitly for Chaquopy bytecode compilation.
- CI installs Python 3.13 in both the APK build and Android emulator jobs. Chaquopy source bytecode compilation is required rather than silently falling back to on-device compilation, so a missing or mismatched build interpreter fails the build early.
- This build-time Python requirement does not add a Termux or Python installation requirement to the owner's phone. The Python runtime remains bundled inside the APK.

## Trust boundary

- Kotlin owns Android APIs, app permissions, Accessibility, Notification Listener access, Android Keystore, encrypted task/memory storage, and consequential-action approvals.
- Python is an in-process local computation/orchestration engine. Its input and output are bounded JSON messages with schema version and request ID.
- The initial Python module uses only the standard library and exposes a fixed operation allowlist: `health` and a bounded arithmetic `calculate` operation.
- The calculator parses Python's AST and interprets only numeric literals, parentheses, unary plus/minus, and a small set of arithmetic operators. It never uses `eval`, `exec`, arbitrary imports, shell commands, filesystem access, or network requests.
- The Kotlin bridge refuses to run on Android's main thread, serializes access to the embedded interpreter, checks input/output size, and validates response schema and request identity.
- The calculator is registered as a non-consequential local tool in JARVIS's existing specialist tool registry. It does not grant new Android permissions or perform phone actions.

## Current limits

This is the phone-local Python runtime foundation, not yet a fully offline conversational AI. The existing `LocalAiProvider` interface still needs a compatible on-device language model and inference backend. Voice, persistent memory, app control, and task execution remain native Android/JARVIS capabilities and must continue using their existing permission and approval paths.

No external server or network connection is required for the Python health check or calculator. Internet-based research and cloud models remain online-only capabilities. Android/HyperOS may limit background services and execution; a physical Redmi validation is required before claiming device acceptance.

## Build/test coverage

- Host Python unit tests verify the JSON contract and safe arithmetic evaluator.
- Android instrumentation tests start Chaquopy in the app process, call the health operation, and execute a local calculation.
- CI's x86_64 emulator tests prove emulator packaging/runtime behavior only; they do not replace testing on the owner's Redmi Note 13 4G.

## Future extension rule

Add new Python capabilities only through explicit versioned operations and strict input/output schemas. Python may propose work, but it must not independently invoke Android APIs or make consequential changes. Native Kotlin must continue to enforce user consent, permissions, idempotency, rate limits, and the approval ledger.