# JARVIS owner device-credential approval

## Approval model

JARVIS owner-signed remote actions use an Android Keystore P-256 signing key that is non-exportable and requires a fresh device screen-lock credential for each signature. The credential-only authenticator is PIN, pattern, or password configured in Android; JARVIS never reads, stores, transmits, or simulates that credential.

The key authorization is per-use (zero-second validity window) and restricted to `AUTH_DEVICE_CREDENTIAL`. The biometric authenticator is not accepted for this key. Android 11 / API 30 or newer is required for the framework's device-credential CryptoObject flow. Devices without a secure lock screen or hardware-backed Keystore are rejected.

## Key rotation and Worker pinning

This design uses a new Android Keystore alias, `jarvis_owner_approval_p256_v2_device_credential`. It creates a new public/private key pair; it does not reuse or silently migrate the earlier biometric key.

Before owner-approved Worker actions can work, the owner must:
1. Ask JARVIS to show the owner signing key registration.
2. Verify the displayed SHA-256 public-key fingerprint through a trusted channel.
3. Manually update the Worker environment's pinned public JWK, owner ID and signing-key ID to the newly displayed values.
4. Verify the Worker has the new registration before attempting an owner-approved action.

The app does not update Worker secrets or variables automatically. Until the new public key is pinned, the Worker must reject old-key and new-key signatures that do not match its configured identity. Keep the previous Worker registration available only as a deliberate rollback choice; do not accept both keys implicitly.

Changing or removing the Android secure screen lock may invalidate the device-credential-bound key. If the key becomes unavailable, JARVIS must stop signing and require an explicit re-registration and Worker re-pinning. It must not silently create a replacement key during a failed signing attempt.

## Scope and limits

The owner reviews the exact action and input before the system credential prompt. Every signature is bound to the existing canonical approval envelope, bounded expiry, exact tool/input, paired-device authentication and Worker's one-time approval consumption. Authentication success alone does not execute an action. No production Worker configuration, key pin, deployment, payment, message, or external side effect is changed by this guide.

API levels below 30 remain unable to use the credential-only per-operation signing path. Other JARVIS features remain available, but owner-signed remote actions fail closed on those versions.
