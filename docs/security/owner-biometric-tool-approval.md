# JARVIS owner-biometric tool approval operations

## Status and scope

This mechanism is a draft integration. Do not enable consequential production execution until the complete Android-to-Worker route tests, Android tests, Worker tests, and review gates pass. The presence of the code or a green compile does not mean that production key provisioning or end-to-end security qualification has occurred.

The Android private key is generated and retained by Android Keystore. It must never be copied to Cloudflare, GitHub, logs, chat, or a file. The Worker receives only the public JWK and exact identity values.

**Current capability boundary:** the Worker registry in this branch currently contains no consequential external-action adapter registered with `owner:approval`. The owner-action route therefore rejects all currently registered tools with HTTP 403. This is intentional fail-closed behavior, not a completed end-to-end action feature. Do not describe biometric approval as production-enabled until a real provider adapter is added, its side effects and postconditions are tested, and the full route has a positive end-to-end test. Read-only discovery and proposal drafting do not constitute submission or delivery.

## 1. Obtain the public registration from the owner's Android device

On the authenticated owner's JARVIS installation, run:

`show owner signing key`

The app displays:
- `owner_id`
- `signing_key_id`
- `fingerprint_sha256`
- `hardware_backed`
- `jwk` (public EC P-256 key only)

Stop if `hardware_backed` is not `true`. Do not copy or export any private key. Verify the fingerprint through a trusted, independent channel with the owner before provisioning. The public JWK coordinates must match the displayed fingerprint and the owner's device registration.

The current Android owner identity is a fixed app identity; it is not proof that the Worker has pinned that identity. The Worker accepts no key-registration request from an ordinary device. Enrollment is an administrator-controlled out-of-band configuration step.

## 2. Pin Worker verification configuration

An authorized Worker administrator must configure these three Worker variables for the intended environment:

- `JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK`: exact public JWK JSON displayed by the owner's device.
- `JARVIS_OWNER_APPROVAL_OWNER_ID`: exact `owner_id` displayed by that device.
- `JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID`: exact `signing_key_id` displayed by that device.

The public JWK should contain only the public EC P-256 coordinates and public metadata (`kty`, `crv`, `x`, `y`, optionally `use`, `alg`, and `kid`). Never include a private `d` member. The configured `kid`, when present, must equal the configured signing-key ID.

Do not enable the route until all three values have been independently verified. Missing configuration intentionally returns service unavailable and blocks execution. This documentation does not authorize or perform any remote configuration change.

## 3. Exact-action approval lifecycle

1. JARVIS shows the exact registered dotted tool name and canonical JSON input in a review dialog.
2. The owner chooses confirm and completes a fresh Android biometric prompt backed by the non-exportable P-256 Keystore key.
3. Android signs a version-1 envelope containing the owner/key identity, random approval ID, exact tool name, exact JSON input, issue time, and expiry. The envelope is valid for at most two minutes.
4. Android posts it over the existing paired-device signed-request channel.
5. The Worker authenticates the paired device, verifies the pinned owner signature, and rejects altered, expired, malformed, or unknown-field envelopes.
6. Only a server-registered tool requiring `owner:approval` can proceed. The route grants no other scopes.
7. The Worker registry checks that the tool name and canonical input match the signed approval, then atomically consumes the approval in D1 before idempotency reads or any tool side effect.

A replay, concurrent duplicate, invalid signature, missing D1 storage, or failed D1 write must fail closed. A successful response is not a substitute for verifying the downstream tool's own postcondition.

## 4. Key rotation and revocation

The current implementation supports one pinned owner key per Worker environment. Rotation requires an administrator-controlled change to the public JWK and matching signing-key ID after the new Android public key has been independently verified. During rotation, the old key must no longer be accepted. There is no self-service enrollment, multi-key overlap, automated recovery, or remote revocation UI in this draft.

If the Android device is lost, compromised, or its owner key must be replaced:
- stop owner-approved execution by removing or invalidating the Worker pin;
- do not attempt to recover or export the old private key;
- provision a new owner key through a trusted device and repeat the independent fingerprint verification;
- verify that the old key can no longer authorize actions before restoring execution.

## 5. Operational boundaries

- Do not add the private key to Worker variables or GitHub secrets.
- Do not treat paired-device authentication alone as owner approval.
- Do not treat owner approval as authorization for unrelated scopes.
- Do not reuse Firecracker mission approval envelopes for Worker tool execution.
- Do not execute an action different from the exact reviewed and signed input.
- Do not merge, deploy, run a live D1 migration, release/install an APK, or perform real external actions without explicit owner authorization.
