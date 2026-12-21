# JARVIS live production-readiness audit — 2026-12-21

## Scope and method

Read-only inspection of the connected Cloudflare account and GitHub repository on 2026-12-21. No secret values were read. No Worker settings, secrets, D1 rows, migrations, deployments, Android devices, marketplace accounts, or payout destinations were modified.

Candidate code reference: PR #334 head `94ef6186dd01c2223bc0dfd88ef84af7dddf1949`. This is a draft, unmerged code candidate and is not the deployed Worker.

## Live Cloudflare findings

### Worker `jarvis-ai-gateway`

The live Worker has these infrastructure bindings:
- `AI` (Workers AI binding)
- `BROWSER`
- `CHAT_LIMITER`
- `DEVICE_DB` (D1)

Existing provider secret names include Gemini, Groq, Grok, and legacy OpenRouter entries. Secret values were not inspected.

The following required production binding names are absent from the live Worker settings:
- `JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK`
- `JARVIS_OWNER_APPROVAL_OWNER_ID`
- `JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID`
- `INCOME_OPERATOR_QUALIFICATION_ATTESTATION`
- `INCOME_OPERATOR_QUALIFICATION_PUBLIC_KEY_JWK`
- `INCOME_OPERATOR_OWNER_ID`
- `INCOME_OPERATOR_QUALIFICATION_ISSUER_ID`
- `INCOME_OPERATOR_QUALIFICATION_SIGNING_KEY_ID`
- `PPH_API_KEY`

The live `WORKERS_AI_ENABLED` variable is `false`. Do not enable a provider until its model access, quota, pricing and failover behaviour have been tested.

### D1 database `jarvis-device-bridge`

Read-only SQL confirms:
- Applied Wrangler migrations: `0001_init.sql` through `0005_gateway_provider_health.sql`.
- Pending candidate migrations: `0006_income_artifacts.sql`, `0007_canonical_missions.sql`, and `0008_owner_action_approvals.sql`.
- Four active device records and **zero rows total** in `device_app_keys` (there are neither active nor revoked registered app keys). The current live device records therefore do not establish any P-256 Android application signing registration.
- The live schema does not yet contain `income_artifacts`, `jarvis_missions`, or `owner_action_approvals`.

The production deployment workflow must remain blocked until the migration set has been reviewed, backed up, applied with explicit owner authorization, and schema-verified.

### D1 database `jarvis-knowledge-memory`

Read-only SQL confirms the tables `knowledge_items`, `learning_preferences`, `learning_runs`, and `learning_sources`. This database has no `d1_migrations` table, so its schema lifecycle is not represented by Wrangler's standard D1 migration history. Do not infer that it is empty or needs a migration; establish its schema ownership and backup procedure separately.

## GitHub qualification at this candidate

For PR #334 head `94ef6186dd01c2223bc0dfd88ef84af7dddf1949`:
- Android/Worker workflow: `worker-typecheck`, `emulator-smoke-test`, `live-self-improvement-integration`, and `build` passed.
- `signed-installable-apk` and `live-browser-run` were skipped.
- Firecracker workflow: `firecracker-unit-tests`, `guest-image-build`, and `firecracker-kvm-vsock-smoke` passed.

Seven runnable jobs passed; two skipped jobs are not passes. These results qualify CI only, not live production behaviour.

## Income and owner-authentication release blockers

1. Provision the owner's public verification JWK, owner ID and signing-key ID through the approved secret/configuration process; verify the public key against the Redmi's enrolled hardware-backed signer. Never upload the private key.
2. Provision an independently signed income qualification attestation and its public verification key. Evidence must be independently reviewed and must not be self-issued by the runtime being qualified.
3. Qualify the live PeoplePerHour account identity, API scopes, proposal credits, country eligibility and provider terms. Sandbox responses are not live qualification.
4. No payout/withdrawal adapter or verified Pakistan payout destination is currently qualified. Earnings/balance display must not be represented as cleared or withdrawable funds.
5. Enrol and test the physical Redmi Note 13 4G using Android Keystore hardware-backed biometric approval and the authenticated paired-device route.
6. Apply D1 migrations only after explicit production authorization, backup, preflight and rollback review.
7. Deploy only an exact merged `main` commit whose required Worker, Android, emulator, live-browser and Firecracker checks all pass.

## Release decision

**NOT PRODUCTION READY.** Keep production deployment, remote D1 migrations, signed APK release, real marketplace submissions, client contact, purchases, withdrawals and payouts disabled until their specific gates pass.

This audit records observed state only. Repeat every live check immediately before any approved rollout because Cloudflare configuration, database contents, credentials, provider terms and CI results can change.


## Follow-up engineering changes — 2026-12-21

The following changes were created as separate draft, unmerged pull requests after the original read-only audit:

- PR #336 adds the authenticated paired-device ID to the signed owner-action approval envelope, verifies it against the device identity authenticated by the gateway request, rejects cross-device relays, and versions the updated envelope as schema v2. A regression test rejects legacy schema-v1 approvals. On current head 6af9a97efd60d43ffea2da003047329944ad2d5f, all four runnable Android/Worker jobs and all three Firecracker jobs passed; live-browser and signed-installable-APK were skipped.
- PR #337 adds a pre-migration production-hostname preflight and post-deploy D1-aware health smoke check to the manual Worker workflow. It requires an HTTPS custom-domain origin, rejects workers.dev and IP literals, verifies through the read-only Cloudflare Worker Domains API that the exact hostname is enabled and attached to jarvis-ai-gateway, and checks the deployed /health response for D1 readiness. Its latest head f0fb9ce87c8c66a1322c9b54f906f6d13ab68bf2 is awaiting CI; intermediate runs were cancelled while the branch was updated, so no pass is claimed.
- PR #338 makes the exact owner-action input scrollable and keeps biometric confirmation disabled until the complete input has been brought into view. A changed tool or input resets the review gate. Its current revision passed seven runnable Android/Worker/emulator/Firecracker jobs; live-browser and signed-APK jobs were skipped.
- PR #339 makes public /health probe the required Device Bridge D1 binding with SELECT 1, returning HTTP 503 unless the database query succeeds. Its regression tests cover missing binding, successful probe, and database failure. On current head 1b0af9a25ffdbe99c6d4a649fecb9a79b3dac3e8, all four runnable Android/Worker jobs and all three Firecracker jobs passed; live-browser and signed-installable-APK were skipped.

These draft changes are not merged or deployed. They do not change the live audit findings above. In particular, production owner-key and income-attestation settings remain absent, no active production app keys are enrolled, the live Device Bridge database remains at migrations 0001–0005, and no qualified payout adapter or verified Pakistan withdrawal destination exists.

The public health endpoint change improves the signal used by the deployment workflow; it does not by itself qualify the marketplace, owner authentication, income qualification, payout, physical device, or full production rollout.

## Updated release decision

**NOT PRODUCTION READY.** Keep the release decision above unchanged until each required configuration, provider, device, migration, CI and operational gate is independently verified on the exact candidate that is approved for deployment.


A follow-up count query confirmed `device_app_keys` has zero rows total, not merely zero non-revoked rows. A physical owner-device pairing/enrollment is required before the device-authenticated approval route can be qualified.

## Latest CI snapshot — 2026-12-21

- PR #336 current schema-v2 head `6af9a97efd60d43ffea2da003047329944ad2d5f`: Android `build`, `worker-typecheck`, `live-self-improvement-integration`, and `emulator-smoke-test` passed; Firecracker `guest-image-build`, `firecracker-unit-tests`, and `firecracker-kvm-vsock-smoke` passed. Seven runnable jobs passed; live-browser and signed-installable-APK were skipped.
- PR #337 current head c33a07a8daa4bfe03ec48e850dfefcf2929a9c47: workflow run 50728706192 is queued/pending. The prior run on head f0fb9ce87c8c66a1322c9b54f906f6d13ab68bf2 has build, Worker type-check and self-improvement integration passing, with emulator smoke still running. The newest additive-migration-guard revision must receive its own completed worker-typecheck/emulator result before it is qualified.
- PR #338 current head `1b75d2e533893462ed6d499cba98679917c85db4`: seven runnable Android/Worker/emulator/Firecracker checks passed; live-browser and signed-installable-APK were skipped.
- PR #339 current head `1b0af9a25ffdbe99c6d4a649fecb9a79b3dac3e8`: Android `build`, `worker-typecheck`, `live-self-improvement-integration`, and `emulator-smoke-test` passed; Firecracker `guest-image-build`, `firecracker-unit-tests`, and `firecracker-kvm-vsock-smoke` passed. Seven runnable jobs passed; live-browser and signed-installable-APK were skipped.

PRs #335–#341 remain draft, open and unmerged; PR #337 depends on PR #339 and PR #341 depends on PR #336. Pending checks are not counted as passes. These CI statuses do not prove production secrets, live provider credentials, schema application, device enrollment, hardware-backed biometric operation on the Redmi, payout eligibility or withdrawal settlement.
## Current provider and device readiness constraints — 2026-12-21

- Read-only Cloudflare API inventory returned zero zones for the account and zero enabled Worker Domains attached to jarvis-ai-gateway. The only currently observed route is the workers.dev hostname. There is no existing domain on this account available to attach, so production is blocked until a domain is added and configured; do not create DNS/domain configuration or purchase a domain without explicit owner authorization.
- PR #341's test-only head failed the emulator test with the expected identity mismatch: the old code selected the legacy Termux ID when both a dedicated-host ID and a legacy ID were stored. The implementation now prefers the dedicated-host ID for the signed gateway request and owner-approval binding. On current head 8c003cd648a9f1eb8a8d6a00ee18bb9550c43e00, Android build, Worker type-check, live self-improvement integration and emulator smoke all passed. The dedicated-host identity test passed; Android instrumentation reported 79 passed and 2 ignored. All three Firecracker jobs passed; live-browser and signed-installable-APK jobs were skipped.
- PR #340's official-provider documentation states PPH's public v3 API has no freelancer withdrawal-submission endpoint; POST /bank-transfers registers an already-made transfer and is not a withdrawal. The PPH Manual lists Pakistan as slow-to-pay for international bank transfers. Keep the PPH payout adapter and user destination verification unqualified.

The release decision remains NOT PRODUCTION READY.
## Saved gateway preference migration — 2026-12-21

PR #344 (fix/migrate-saved-jarvis-gateway-url-20261221) addresses upgrade behaviour: an existing install could have the old built-in workers.dev URL saved in ai_gateway_url, which would override the new BuildConfig release default. The new resolver migrates only that exact legacy default to the verified release origin, preserving any other owner-configured HTTPS gateway. The same resolver is used by the chat/settings screen, background mission reconciliation and cloud voice synthesis. Four instrumentation tests cover exact legacy migration, owner-configured URL preservation, missing setting and invalid URL fallback.

Current PR #344 head d55145d267dbc226074e39c72c69e33f10d3839f: Worker/type-check and live self-improvement integration passed; Android build and emulator smoke were still running at this snapshot.

## Current active branch validation — 2026-12-21

- PR #337 strict deploy gate, head 7a8b21fee9a41255704449ebf655cfca51d6bbaf: Android build, emulator smoke, Worker/type-check (including deploy-gate tests, Worker suite, PPH sandbox contract, local D1 migration apply and Wrangler dry-run), and live self-improvement integration passed. Live-browser and signed-installable-APK jobs were skipped by workflow conditions.
- PR #343 signed release gate, head d36582434e6eedf9918ae49f0915a246ee3d3c28, based on PR #337: Android build, emulator smoke, Worker/type-check, and live self-improvement integration passed. Emulator report: 78 passed, 2 ignored. Live-browser and signed-installable-APK jobs were skipped by workflow conditions. The release workflow code was validated, not dispatched.
- PR #344 saved gateway URL migration, head d55145d267dbc226074e39c72c69e33f10d3839f: Worker/type-check and live self-improvement integration passed; Android build passed; emulator smoke was still in progress at this snapshot.
- PR #341 dedicated-host primary identity: all runnable Android/Worker and Firecracker jobs passed. Its emulator test proved that when both host and legacy IDs are stored, the dedicated-host ID is selected by both request signing and owner approvals; Android instrumentation reported 79 passed and 2 ignored.

All these PRs remain draft and unmerged. No production workflow was dispatched, no DNS/domain or Cloudflare settings were changed, no D1 migration was applied remotely, and no APK was signed/published/installed.