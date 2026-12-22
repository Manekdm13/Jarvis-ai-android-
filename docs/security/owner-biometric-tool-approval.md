# JARVIS owner device-PIN tool approval operations

## Status and scope

This mechanism is a draft integration. Do not enable consequential production execution until the complete Android-to-Worker route tests, Android tests, Worker tests, and review gates pass. The presence of the code or a green compile does not mean that production key provisioning or end-to-end security qualification has occurred.

The Android private key is generated and retained by Android Keystore. It must never be copied to Cloudflare, GitHub, logs, chat, or a file. The Worker receives only the public JWK and exact identity values.

**Current capability boundary:** this branch now includes PeoplePerHour marketplace actions protected by `owner:approval`: proposal submission, WorkStream message/file delivery, and invoice creation. Each requires an exact-action approval envelope and provider-side reconciliation; ordinary discovery, account reads, preparation, and readiness checks remain read-only. The adapter is not yet production-qualified: the official sandbox contract smoke and Worker tests must pass on the current head; a real member API key and account scopes must be provisioned out-of-band; the live account identity, proposal credits, funding and invoiceable WorkStream states must be verified; and the Android-to-Worker device credential route must be exercised on the owner's Redmi Note 13 4G. The current adapter does not verify or initiate withdrawals or prove a Pakistan payout destination. Sandbox records, mocked provider responses, and a green compile are not proof of live income readiness.

## Device-credential-only Android security contract

- Owner signing is supported only on Android 11 (API 30) or later. Older Android versions fail closed; there is no biometric fallback.
- The app requests `DEVICE_CREDENTIAL` only. Android defines this as the device's configured secure screen-lock credential; it can be a PIN, pattern, or password. The app cannot inspect or force a numeric PIN. To meet the owner's numeric-PIN requirement, configure a numeric PIN in Android Settings and verify it on the target device.
- The Keystore key is auth-per-use and accepts only `AUTH_DEVICE_CREDENTIAL`; the system prompt is configured with only `DEVICE_CREDENTIAL`, never a biometric authenticator.
- Android's device-credential API may accept the secure lock-screen credential configured on the phone (PIN, pattern, or password). It cannot force numeric PIN if the phone is configured with another credential type. Set a device PIN in Android Settings if numeric PIN entry is required.
- A secure lock screen and hardware-backed Keystore key are mandatory. Cancellation, missing credentials, unsupported API level, or non-hardware-backed keys block signing.
- The migration uses a new Keystore alias. The resulting public-key fingerprint changes and must be enrolled/pinned out of band; never reuse the old biometric key registration.
- The legacy biometric alias is intentionally retained but is never loaded or used by this implementation. Do not delete it until the new public key is pinned and verified in the Worker; key retirement must be an explicit, separately reviewed step.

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

The public JWK must be pinned as the exact public registration displayed by Android. It must be a P-256 EC verification key with canonical 32-byte `x` and `y` coordinates, `kid` exactly equal to the configured signing-key ID, `alg: "ES256"`, and `use: "sig"`. Optional `ext` must be `true`; optional `key_ops` must be exactly `["verify"]`. Unsupported JWK fields are rejected. Never include a private `d` member or add private/unknown metadata. Do not strip the public `kid`, `alg`, or `use` properties when copying the value into Cloudflare.

Do not enable the route until all three values have been independently verified. Missing configuration intentionally returns service unavailable and blocks execution. This documentation does not authorize or perform any remote configuration change.

## 3. Exact-action approval lifecycle

1. JARVIS shows the exact registered dotted tool name and canonical JSON input in a review dialog.
2. The owner chooses confirm and completes a fresh Android device-credential prompt backed by the non-exportable P-256 Keystore key.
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
- The PeoplePerHour adapter is fail-closed when `PPH_API_KEY` is absent. Provision the member key only as a Cloudflare Worker secret; never commit it, print it, or paste it into chat. Keep `PPH_SANDBOX_ENABLED` explicitly separate from live configuration.
- Proposal, delivery, and invoice commands are consequential marketplace writes. Review the exact project/WorkStream, amount, deposit, currency, line items, attachment and message before each fresh device credential approval. Do not start work before a real award, active WorkStream, and required funding confirmation.
- A proposal POST, file upload, WorkStream message, or invoice POST with an ambiguous network outcome must be reconciled against the provider before retrying. Never generate a new idempotency key for a retry of an uncertain action.
- No payout/withdrawal adapter is enabled. Read platform earnings and balances only; do not claim that a Pakistani bank or wallet destination is verified.
- Do not merge, deploy, run a live D1 migration, release/install an APK, or perform real external actions without explicit owner authorization.
