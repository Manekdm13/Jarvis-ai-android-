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

### Root-owned ES256 pin file

The repository now includes `sandbox.firecracker_host.owner_signature.PinnedP256OwnerVerifier`. It verifies ES256 using the system OpenSSL implementation and accepts only a public P-256 JWK. It rejects private JWK material, unknown JWK fields, non-canonical DER signatures, key-ID mismatches, and oversized payloads.

An administrator can create `/etc/jarvis-host/owner-key.json` containing the exact values displayed by JARVIS:

```json
{
  "schema_version": 1,
  "owner_id": "jarvis-owner-primary",
  "signing_key_id": "<exact signing_key_id shown by JARVIS>",
  "public_key_jwk": {
    "kty": "EC",
    "crv": "P-256",
    "x": "<exact public JWK x value>",
    "y": "<exact public JWK y value>",
    "use": "sig",
    "alg": "ES256",
    "kid": "<the same exact signing_key_id>"
  }
}
```

The file must be owned by root, mode `0400`, and stored in a root-owned directory that is not group/world writable. OpenSSL must be installed on the host. The loader refuses symlinked, writable, oversized, duplicate-key, or unexpected configuration. The JWK is public material; the Android private key must never be exported.

The administrator-supplied runtime factory can load the pin and pass the same identity and verifier into the request builder:

```python
from sandbox.firecracker_host.owner_signature import load_pinned_owner_signature_verifier

owner_verifier = load_pinned_owner_signature_verifier(
    "/etc/jarvis-host/owner-key.json"
)
# Pass owner_verifier.owner_id, owner_verifier.signing_key_id,
# and owner_verifier to configure_firecracker_validation(...).
```

The helper is implemented and unit-tested, but the runtime factory must still be administrator-supplied, SHA-256 pinned, and wired to the exact host service configuration. A public-key pin file alone does not qualify the host or enable execution.

## Still required before execution

The host workspace-preview flow must provide the exact workspace digest and scope that the user is approving. The current mission store does not yet persist the complete task/approval envelope, and the Android owner-signing primitive is not yet wired into the three-engine execution coordinator. The dedicated host runtime factory and its root-owned owner-key pin configuration, production host, observer and receipt keys, and independent host qualification also remain external prerequisites.

Until those pieces are implemented and qualified, missions remain waiting/blocked. Do not paste private keys, host tokens, or other credentials into ChatGPT or the repository.
