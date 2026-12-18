# Android owner-approval key enrollment

This is a key-enrollment step only. It does not provision or qualify a dedicated host, create an execution approval, or enable guest execution.

## Generate the public registration

On the trusted JARVIS Android device, send:

```text
show owner signing key
```

The app creates or reuses a non-exportable P-256 signing key in Android Keystore and displays only:

- `owner_id`: `jarvis-owner-primary`
- `signing_key_id`: derived from the SHA-256 fingerprint of the encoded public key
- `fingerprint_sha256`: full public-key fingerprint
- `jwk`: public P-256 JWK (`kty=EC`, `crv=P-256`, `use=sig`, `alg=ES256`, `kid`)

The private key is never exported. Signing requires a per-use Android biometric crypto operation, and the app refuses signing if Android does not report the key as hardware-backed. Biometric enrollment changes invalidate the key; a replacement key must be pinned separately by the host administrator.

## Host-side pinning contract

Before accepting any approval, the administrator-supplied root-owned runtime factory must:

1. Pin the exact public JWK, `owner_id`, and `signing_key_id` in root-owned host configuration.
2. Verify the detached signature using ECDSA P-256 with SHA-256 (ES256). The Android signature string is unpadded base64url of the ASN.1 DER ECDSA signature.
3. Decode the signature and verify it over UTF-8 canonical JSON of the complete approval object **excluding only** the `signature` field. Canonical JSON uses lexicographically sorted object keys, compact separators (no spaces), UTF-8 strings without ASCII escaping, and rejects non-finite/non-integer numeric values.
4. Independently enforce owner, mission, task, attempt, workspace digest, fencing token, profile, path allowlist, resource caps, expiry, and deny-all network policy using the host's existing `verify_owner_approval` implementation.

Never trust an owner ID or key ID supplied only by the approval envelope. Never accept the Android device-pairing key as the owner key. The host's expected owner/key identities and public key must come from protected administrator configuration.

## Still required before execution

The host workspace-preview flow must provide the exact workspace digest and scope that the user is approving. The current mission store does not yet persist the complete task/approval envelope, and the Android owner-signing primitive is not yet wired into the three-engine execution coordinator. The dedicated host runtime factory, production owner verifier, production host, observer and receipt keys, and independent host qualification also remain external prerequisites.

Until those pieces are implemented and qualified, missions remain waiting/blocked. Do not paste private keys, host tokens, or other credentials into ChatGPT or the repository.
