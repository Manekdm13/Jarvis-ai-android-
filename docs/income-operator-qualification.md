# Income-operator qualification attestations

The readiness endpoint accepts production qualification evidence only through a detached P-256 signature from an independently pinned issuer. Tool registration, mock adapters, unit tests, GitHub Actions, and this signing utility do not qualify a capability by themselves.

## Trust model

- The qualification authority holds the P-256 private key outside Cloudflare Workers and outside this repository.
- The Worker receives only the public P-256 JWK, signed attestation JSON, expected owner ID, expected issuer ID, and expected signing-key ID.
- The issuer must be operationally independent from the JARVIS tool registry and must sign only after checking the real credential scopes, provider health, owner authentication, host attestation, end-to-end postconditions, and payout destination applicable to each capability.
- Every qualification item carries a human-auditable evidence identifier, SHA-256 digest, and qualification timestamp. Keep the underlying evidence in a separate controlled evidence store.
- The Worker does not fetch or reinterpret the evidence records. The trusted issuer attests that the referenced records were independently reviewed. A digest or signature is not a substitute for the underlying evidence.
- The Worker never accepts a private JWK. The verifier requires a public P-256 verify-only key, a matching pinned owner/issuer/key ID, a valid signature, an unexpired manifest, and evidence no older than seven days.
- Missing or invalid configuration yields no qualification flags. The readiness response remains blocked rather than inferring readiness.

## Attestation schema

Create an unsigned JSON object with exactly these top-level fields:

```json
{
  "schema_version": 1,
  "owner_id": "jarvis-owner-01",
  "issuer_id": "independent-qualification-authority",
  "signing_key_id": "income-qualification-p256-v1",
  "issued_at_ms": 1797768000000,
  "expires_at_ms": 1798372800000,
  "qualification_evidence": {
    "incomeSearchProviderHealth": {
      "evidence_id": "search-provider-live-probe-2026-12-20",
      "evidence_sha256": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "qualified_at_ms": 1797767999000
    }
  }
}
```

Only the sixteen keys exported by `INCOME_OPERATOR_QUALIFICATION_KEYS` are accepted. Include only the capabilities independently qualified. Each entry must contain exactly `evidence_id`, `evidence_sha256`, and `qualified_at_ms`. The manifest is capped at 4 KB; the public JWK is capped at 2 KB. The manifest lifetime and each evidence age are capped at seven days.

## Payout adapter qualification

Payout readiness is split into two independent capabilities and must never be inferred from an invoice or balance read:

- `payoutAdapterQualified` requires real registered tools to inspect provider payout options, submit a withdrawal only after a fresh owner device-credential approval, and reconcile the provider's final settlement status.
- `payoutDestinationVerified` requires separate evidence that the receiving destination belongs to the owner and is accepted by the selected provider route.

The readiness evaluator also requires these registered tool names: `payout.adapter.destination.read`, `payout.adapter.withdrawal.submit`, `payout.adapter.withdrawal.read`, and `payout.destination.verify`. The withdrawal submission tool must declare `owner:approval` and use the same exact-action signature and durable one-time consumption path as other consequential writes.

**Current state:** no provider payout/withdrawal adapter is registered. Do not issue `payoutAdapterQualified` or `payoutDestinationVerified` until a real provider-supported flow exists, is independently tested, and has owner-controlled evidence. Invoice totals and platform balances are not cleared or received funds. This absence intentionally keeps end-to-end income readiness false.

## Offline signing

Generate or import the P-256 issuer key on the qualification authority machine. Keep its private JWK in a protected location outside the repository. Export only the public JWK for the Worker.

Sign an unsigned manifest using the offline Node utility:

```sh
node scripts/sign_income_operator_qualification.mjs \
  ./unsigned-qualification.json \
  /secure/offline/income-qualification-private.jwk.json \
  ./signed-qualification.json
```

The output signature is base64url-encoded 64-byte P-256 ECDSA (SHA-256) over canonical JSON with recursively sorted object keys and the signature field omitted. The utility never writes or prints the private key.

## Worker configuration

Configure these values in the intended Worker environment after the issuer and qualification checks have actually been established:

- `INCOME_OPERATOR_QUALIFICATION_ATTESTATION`: the complete signed JSON manifest.
- `INCOME_OPERATOR_QUALIFICATION_PUBLIC_KEY_JWK`: public-only P-256 JWK JSON.
- `INCOME_OPERATOR_OWNER_ID`: exact primary paired-device ID expected in the manifest; on each authenticated chat request, the Worker also checks that it equals the P-256-authenticated requesting device ID.
- `INCOME_OPERATOR_QUALIFICATION_ISSUER_ID`: exact independent issuer ID.
- `INCOME_OPERATOR_QUALIFICATION_SIGNING_KEY_ID`: exact pinned key ID.

Use the environment's secret/variable manager. Never put the private JWK in Wrangler configuration, Git, CI logs, chat, or the Worker. Rotate the key only through an explicit issuer/key-rotation review and update the pinned public key and key ID together.

## Production boundary

A valid signed qualification manifest only qualifies the capabilities explicitly named in it and only while all required tools are registered. It does not create missing adapters or authorize client contact, proposal submission, contract acceptance, spending, external sharing, source execution, app installation, or payout changes. Those actions retain their separate owner-approval and platform-permission gates.
