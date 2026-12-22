# JARVIS device-PIN owner approval design

**Date:** 2026-12-23

## Decision

Owner approval on Android uses the secure device credential only. The application must not accept biometric authentication for this owner-signing flow.

## Android contract

- Require Android 11 / API 30 or newer because device-credential-only auth-per-use signing is supported through the platform authenticator APIs on that baseline.
- Generate a non-exportable P-256 signing key in Android Keystore with per-use authentication and `KeyProperties.AUTH_DEVICE_CREDENTIAL` only.
- Configure the system `BiometricPrompt` authenticator set to `DEVICE_CREDENTIAL` only. Do not combine it with `BIOMETRIC_STRONG` or `BIOMETRIC_WEAK`; do not provide a biometric fallback.
- Require a configured secure lock screen and hardware-backed key storage. Fail closed if either requirement cannot be established.
- Android's device credential represents PIN, pattern, or password. The app cannot force numeric PIN independently of the device's configured lock-screen credential.
- Use a new Keystore alias for this policy. Delete the legacy biometric signing alias only after the new key has been successfully created or retrieved. The new public key fingerprint must be pinned out of band; never export or transmit the private key.
- Every approval requires a fresh per-use authentication and signs only the exact canonical envelope already enforced by the Worker.

## Preserved backend contract

Keep paired-device request authentication, pinned P-256 public-key verification, exact tool/input binding, two-minute envelope expiry, explicit `owner:approval` scope, and atomic one-time D1 consumption unchanged. Invalid, missing, expired, mismatched, cancelled, or replayed approvals must not execute side effects.

## Validation

Unit tests must prove that the configured authenticator set is exactly `DEVICE_CREDENTIAL`, that biometric bits are absent, and that API levels below 30 fail closed. Android build, unit tests, emulator smoke, Worker tests, and TypeScript checks are required. Physical Redmi Note 13 4G validation remains required before production qualification.

## Safety

This change does not enroll or pin a production key, change Cloudflare configuration, apply migrations, deploy, merge, sign or install an APK, or perform a real external action.