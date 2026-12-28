# Owner Device-Credential Tool Approval Design

## Intent
Connect the existing Android Keystore owner signer to the Worker tool registry so a consequential tool can run only after the primary owner reviews the exact tool and input, completes a fresh Android device-lock credential operation, and the Worker verifies the detached signature against an explicitly pinned public key.

## Goals
- Reuse the existing non-exportable P-256 Android Keystore identity and paired-device request authentication.
- Add a distinct, versioned exact-tool approval envelope; do not reuse the Firecracker mission/task envelope.
- Pin the owner public JWK, owner ID, and signing-key ID in Worker configuration. Enrollment is explicitly out-of-band; the Worker must never trust a key supplied by an approval request.
- Verify ES256 signatures, strict canonical JSON, owner/key identity, expiry, tool name, and exact canonical input before creating trusted context.
- Route only the signed tool/input through the existing server-owned tool registry.
- Grant only `owner:approval`; all additional scopes remain independently required and unavailable unless separately authorized.
- Consume each approval atomically through the existing D1-backed one-time store before any tool side effect.
- Keep all work on a draft branch/PR; no merge, deployment, remote migration, APK release/install, or real external action.

## Non-goals
- No automatic key enrollment, key rotation, account recovery, or permission expansion.
- No reuse of owner approval as a device pairing credential.
- No broad execution enablement for tools requiring other scopes.
- No automatic submission, publishing, payment, purchase, deletion, or marketplace action without the exact action being reviewed and signed after device-lock credential verification.

## Approaches
1. **Pinned Worker configuration + signed exact-action envelope (chosen).** The owner exports the public JWK once and an administrator pins the exact owner ID, key ID, and JWK in Worker configuration. This avoids circular trust and avoids an unauthenticated first-key-wins enrollment endpoint. The trade-off is a manual, documented provisioning step.
2. **Self-service first-use enrollment.** Rejected because an unauthenticated or merely paired device could race to register an attacker key unless a separate trusted bootstrap ceremony is designed.
3. **Reuse the Firecracker mission envelope.** Rejected because it binds mission/task/workspace constraints, not a specific Worker tool and canonical JSON input.

## Contract
The signed JSON envelope contains exactly:
- `schema_version`: integer 1
- `owner_id`: pinned owner identifier
- `signing_key_id`: pinned key identifier
- `approval_id`: cryptographically random unique identifier
- `tool_name`: exact registered dotted tool name
- `input`: exact JSON input object reviewed by the owner
- `issued_at_ms`: safe integer timestamp
- `expires_at_ms`: safe integer, after issue time, at most 2 minutes later
- `signature`: canonical base64url-encoded ASN.1 DER ECDSA P-256 signature over canonical JSON of every preceding field

The Worker imports only the configured public P-256 JWK, converts canonical DER ECDSA to WebCrypto's 64-byte P1363 representation, verifies SHA-256 ECDSA, checks expiry and identity, and derives `OwnerActionApproval` using the exact canonical input. Client-supplied scopes, trusted context, or verified flags are forbidden.

## Execution
The Android app first presents the exact tool name and canonical input in a confirmation dialog, then requests a fresh Android 11+ device-lock credential signature with a hardware-backed Keystore key, then posts the signed envelope using the already-paired device signature headers. The Worker authenticates the paired device, verifies the owner signature, constructs a server-owned registry, and invokes only the signed tool/input with `grantedScopes: ["owner:approval"]` and the verified approval. ToolRegistry enforces any additional required scopes and D1 consumes the approval once before side effects. Missing pin configuration, failed device authentication, invalid signature, malformed input, expired approval, missing scope, or D1 failure fails closed.

## Configuration
Worker variables: `JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK`, `JARVIS_OWNER_APPROVAL_OWNER_ID`, and `JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID`. These are public verification configuration, not private signing material. The Android private key remains non-exportable. Documentation must explain how to obtain the public registration output and pin the three exact values without sharing private keys or tokens.

## Verification
Worker tests cover valid and invalid signatures, changed tool/input, wrong owner/key, malformed/ambiguous DER, expiry/future issue time, missing configuration, missing scopes, approval replay/concurrency, and D1 failure. Android tests cover envelope construction, strict input validation, canonical bytes, and signer callback behavior. Integration tests prove no tool runs before successful paired-device authentication + owner signature verification and exactly one execution can consume an approval. CI must run Worker tests/type-check and Android unit/build/emulator checks. No live D1 migration or deployment is part of validation.


## Android authenticator profile

The active implementation requires Android 11 / API 30 or newer and a secure device lock. Android Keystore authorizes a single signature operation with a zero-second validity window and `AUTH_DEVICE_CREDENTIAL`. The prompt permits only `DEVICE_CREDENTIAL` (PIN, pattern, or password). It does not fall back to biometrics. A new Keystore alias and public key are used; the Worker pin is updated manually only after independent fingerprint verification.
