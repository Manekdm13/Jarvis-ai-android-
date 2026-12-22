# Android-first device enrollment design

**Date:** 2026-12-23

## Intent

Allow the Redmi-targeted JARVIS Android app to enroll its own P-256 request-signing key with the existing Worker gateway without requiring Termux or embedding a shared bootstrap token in the APK. This restores the app's direct signed-gateway path while preserving the existing Worker trust boundary.

## Current evidence

- The production Worker has four active device rows but zero rows in `device_app_keys`; signed Android requests therefore have no enrolled public key to verify.
- `POST /v1/device/pairing/complete` already accepts a device ID, a one-time pairing code, and a public P-256 JWK, consumes the challenge, and inserts the key.
- Challenge creation at `POST /v1/device/pairing/challenge` currently requires an enrolled device's bootstrap token. The Android UI consequently tells the user to obtain the code from Termux.
- The Android app already creates a non-exportable P-256 Android Keystore key and can complete the existing pairing endpoint.

## Approaches considered

1. **Keep Termux as the challenge issuer.** Rejected: it keeps the Android app dependent on a separate runtime and conflicts with the Redmi-only product direction.
2. **Embed or enter the Worker bootstrap token in the APK/app.** Rejected: it exposes a high-privilege shared credential and creates an avoidable secret-handling burden.
3. **Use an account-authorized Cloudflare control-plane operation to provision a short-lived D1 challenge, then complete pairing in Android.** Selected: Cloudflare account authorization is the bootstrap trust root; the app generates and retains its own P-256 key; only the one-time challenge and public key cross the network. No Worker route or shared APK credential is added.

## User-visible flow

1. In JARVIS, the owner says `prepare phone pairing`.
2. Android creates or reuses a pending random device ID, creates the corresponding P-256 key in Android Keystore, and displays the device ID plus public-key fingerprint. It does not display a private key or bootstrap token.
3. An authorized operator uses the connected Cloudflare account to create a D1 device row and a 256-bit one-time challenge for that exact device ID. Only the SHA-256 challenge hash is stored. The challenge expires after five minutes and is single-use; the existing Worker enforces the five-attempt limit and consumes it.
4. The owner enters the returned code with `complete phone pairing <code>`. Android sends the device ID, code, and public P-256 JWK to the existing pairing-completion route.
5. The Worker consumes the challenge and inserts the public key. Android stores the paired device ID in encrypted preferences. Subsequent gateway requests use the existing replay-protected P-256 signature headers.

## Security and scope

- No bootstrap token, provider key, Cloudflare API token, or private key is embedded in the APK or copied into chat.
- The one-time challenge is generated with cryptographically secure randomness, has at least 256 bits of entropy, is stored only as SHA-256, expires within five minutes, and is consumed once.
- The device public key must be P-256 and must not contain private JWK material.
- Device pairing is not owner authorization. The separate owner approval key remains PIN/device-credential-only and signs each consequential action independently.
- Do not relax paired-device authentication, request replay protection, device revocation, or Worker authorization.
- Do not reuse a device ID that already has a non-revoked app key. A new install gets a new random device ID.
- The D1 device row's required token_hash is an opaque random hash only; no bootstrap token is issued to the Android app. Signed Android routes continue to use the public-key authentication path.
- This work does not execute a production D1 write, change Worker configuration, deploy, merge, sign/release/install an APK, or perform any external action.

## Validation

- Android tests prove pending ID stability, valid ID shape, Keystore key creation, public-key fingerprint stability, and that private key material is never returned.
- Android command tests prove preparation and completion commands fail closed on missing/invalid input and preserve the pending enrollment on a failed pairing.
- Existing Worker pairing tests continue to prove invalid, expired, replayed, and malformed challenges or keys are rejected.
- Run Android unit/build/emulator tests and full Worker tests/type-check.
- Physical Redmi Note 13 4G pairing and authenticated gateway smoke remain required before production qualification.
