# Phone-local Python runtime

## Goal

JARVIS remains one Android application. The embedded Python interpreter is packaged inside the existing APK using Chaquopy; Termux is not required for everyday runtime use. The current implementation selects Python 3.13 and bundles the `arm64-v8a` ABI for the Redmi Note 13 4G target and `x86_64` for the CI emulator.

## Build prerequisites

- Android builds require a host Python 3.13 interpreter on PATH; Gradle is configured to use python3.13 explicitly for Chaquopy bytecode compilation.
- CI installs Python 3.13 in both the APK build and Android emulator jobs. Chaquopy source bytecode compilation is required rather than silently falling back to on-device compilation, so a missing or mismatched build interpreter fails the build early.
- This build-time Python requirement does not add a Termux or Python installation requirement to the owner's phone. The Python runtime remains bundled inside the APK.

## Trust model — in-process trusted code, not a sandbox

Chaquopy explicitly runs Python inside the Android app process; it is not a separate security principal. Its documented bridge can call Java APIs, and its Python runtime can read bundled data files and write to its app-private home directory. Therefore Python shares the app's process identity and must be treated as trusted first-party code. The Kotlin/Python JSON contract is an interface and code-review boundary, not OS-level isolation.

Official references:
- Chaquopy FAQ (in-process execution, interruption limits, file access): https://www.chaquo.com/chaquopy/doc/current/faq.html
- Chaquopy Python API (Java classes and Python-to-Java interop): https://www.chaquo.com/chaquopy/doc/current/python.html
- Chaquopy Java API (calling Python from Kotlin/Java): https://www.chaquo.com/chaquopy/doc/current/java.html

Current restrictions and guarantees:
- Kotlin is the sole intended owner of Android API usage, app permissions, Accessibility, Notification Listener access, Android Keystore, encrypted task/memory storage, and consequential-action approvals. This is an architectural rule enforced by reviewed first-party code; it is not a sandbox against malicious or compromised Python code.
- Python receives bounded JSON messages with schema version and request ID. The Kotlin bridge enforces an operation allowlist, request/response byte limits, a background-thread requirement, response schema and request identity.
- The current bundled Python module exposes only `health` and bounded arithmetic `calculate`. It imports a reviewed standard-library subset, parses arithmetic with Python's AST, and interprets only numeric literals, parentheses, unary plus/minus and a small set of arithmetic operators.
- The current module source itself performs no network I/O, filesystem operations, subprocess execution, dynamic imports, `eval`, or `exec`. A host-side AST regression test guards the import list and rejects dangerous dynamic/file-execution calls. These checks keep the shipped first-party module narrow; they do not remove Python's underlying process privileges.
- Never pass user-supplied or model-generated Python source to this interpreter, load modules from writable storage, add unreviewed third-party packages, or rely on the JSON allowlist to contain hostile Python code.
- Genuinely untrusted code must run in a separately isolated execution environment with an independent security principal and explicit resource/egress limits, not in the embedded app interpreter. The calculator remains a non-consequential local tool and does not itself perform phone actions.

## Current limits

This document covers the embedded Python tools/orchestration runtime, not language-model inference. The separate Kotlin + LiteRT-LM offline conversational provider is implemented in draft PR #377 and documented in `OFFLINE_LOCAL_MODEL.md`; it is not part of Python and still requires physical Redmi qualification before device acceptance. Voice, persistent memory, app control, and task execution remain native Android/JARVIS capabilities and must continue using their existing permission and approval paths.

No external server or network connection is required for the Python health check or calculator. Internet-based research and cloud models remain online-only capabilities. Android/HyperOS may limit background services and execution; a physical Redmi validation is required before claiming device acceptance.

## Build/test coverage

- Host Python unit tests verify the JSON contract and safe arithmetic evaluator.
- Android instrumentation tests start Chaquopy in the app process, call the health operation, and execute a local calculation.
- CI's x86_64 emulator tests prove emulator packaging/runtime behavior only; they do not replace testing on the owner's Redmi Note 13 4G.

## Future extension rule

Add new Python capabilities only through explicit versioned operations and strict input/output schemas. Python may propose work, but it must not independently invoke Android APIs or make consequential changes. Native Kotlin must continue to enforce user consent, permissions, idempotency, rate limits, and the approval ledger.