import test from "node:test";
import assert from "node:assert/strict";
import {
  canonicalIncomeOperatorQualificationPayload,
  verifyIncomeOperatorQualificationAttestation,
} from "../src/income_operator_qualification.ts";

const DAY = 24 * 60 * 60 * 1000;
const NOW = Date.UTC(2026, 11, 20, 12, 0, 0);
const CONFIG = {
  expectedOwnerId: "jarvis-owner-01",
  expectedIssuerId: "independent-qualification-authority",
  expectedSigningKeyId: "income-qualification-p256-v1",
};

function base64Url(bytes) {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function signedManifest(pair, overrides = {}) {
  const manifest = {
    schema_version: 1,
    owner_id: CONFIG.expectedOwnerId,
    issuer_id: CONFIG.expectedIssuerId,
    signing_key_id: CONFIG.expectedSigningKeyId,
    issued_at_ms: NOW - 1_000,
    expires_at_ms: NOW + DAY,
    qualification_evidence: {
      incomeSearchProviderHealth: {
        evidence_id: "search-provider-live-probe-2026-12-20",
        evidence_sha256: "a".repeat(64),
        qualified_at_ms: NOW - 2_000,
      },
      incomeSourceReaderQualified: {
        evidence_id: "source-reader-live-probe-2026-12-20",
        evidence_sha256: "b".repeat(64),
        qualified_at_ms: NOW - 2_000,
      },
    },
    ...overrides,
    signature: "",
  };
  const signature = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    pair.privateKey,
    canonicalIncomeOperatorQualificationPayload(manifest),
  );
  manifest.signature = base64Url(new Uint8Array(signature));
  return manifest;
}

async function fixture() {
  const pair = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" },
    true,
    ["sign", "verify"],
  );
  const publicJwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const manifest = await signedManifest(pair);
  return {
    pair,
    publicJwk,
    manifest,
    config: {
      ...CONFIG,
      nowMs: NOW,
      attestationJson: JSON.stringify(manifest),
      publicKeyJwkJson: JSON.stringify(publicJwk),
    },
  };
}

test("a valid pinned P-256 attestation yields only the signed, fresh qualification evidence", async () => {
  const f = await fixture();
  const result = await verifyIncomeOperatorQualificationAttestation(f.config);

  assert.equal(result.attestation.status, "verified");
  assert.equal(result.attestation.issuerId, CONFIG.expectedIssuerId);
  assert.equal(result.attestation.signingKeyId, CONFIG.expectedSigningKeyId);
  assert.equal(result.attestation.expiresAt, new Date(NOW + DAY).toISOString());
  assert.deepEqual(Object.keys(result.evidence).sort(), [
    "incomeSearchProviderHealth",
    "incomeSourceReaderQualified",
  ]);
  assert.equal(result.evidence.incomeSearchProviderHealth, true);
  assert.equal(result.attestation.evidenceReferences.length, 2);
  assert.ok(result.attestation.evidenceReferences.every((item) =>
    /^[a-f0-9]{64}$/.test(item.evidenceSha256)));
});

test("signature tampering and unpinned identities reject all qualification evidence", async () => {
  const f = await fixture();
  const tampered = structuredClone(f.manifest);
  tampered.qualification_evidence.incomeSearchProviderHealth.evidence_sha256 = "c".repeat(64);
  const tamperedResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(tampered),
  });
  assert.equal(tamperedResult.attestation.status, "rejected");
  assert.deepEqual(tamperedResult.evidence, {});

  const wrongOwner = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    expectedOwnerId: "another-owner",
  });
  assert.equal(wrongOwner.attestation.status, "rejected");
  assert.deepEqual(wrongOwner.evidence, {});

  const wrongIssuer = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    expectedIssuerId: "untrusted-issuer",
  });
  assert.equal(wrongIssuer.attestation.status, "rejected");
  assert.deepEqual(wrongIssuer.evidence, {});
});

test("expired, overlong and stale-evidence attestations are rejected", async () => {
  const f = await fixture();
  const expired = await signedManifest(f.pair, {
    expires_at_ms: NOW - 1,
  });
  const expiredResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(expired),
  });
  assert.equal(expiredResult.attestation.status, "rejected");

  const overlong = await signedManifest(f.pair, {
    expires_at_ms: NOW + 8 * DAY,
  });
  const overlongResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(overlong),
  });
  assert.equal(overlongResult.attestation.status, "rejected");

  const staleEvidence = await signedManifest(f.pair, {
    qualification_evidence: {
      incomeSearchProviderHealth: {
        evidence_id: "stale-probe",
        evidence_sha256: "d".repeat(64),
        qualified_at_ms: NOW - 8 * DAY,
      },
    },
  });
  const staleResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(staleEvidence),
  });
  assert.equal(staleResult.attestation.status, "rejected");
  assert.deepEqual(staleResult.evidence, {});
});

test("unknown qualification keys, missing evidence fields and private public-key material fail closed", async () => {
  const f = await fixture();
  const unknown = await signedManifest(f.pair, {
    qualification_evidence: {
      inventedCapability: {
        evidence_id: "invented",
        evidence_sha256: "e".repeat(64),
        qualified_at_ms: NOW - 2_000,
      },
    },
  });
  const unknownResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(unknown),
  });
  assert.equal(unknownResult.attestation.status, "rejected");

  const malformed = await signedManifest(f.pair, {
    qualification_evidence: {
      incomeSearchProviderHealth: {
        evidence_id: "no-hash",
        qualified_at_ms: NOW - 2_000,
      },
    },
  });
  const malformedResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    attestationJson: JSON.stringify(malformed),
  });
  assert.equal(malformedResult.attestation.status, "rejected");

  const privateJwk = await crypto.subtle.exportKey("jwk", f.pair.privateKey);
  const privateKeyResult = await verifyIncomeOperatorQualificationAttestation({
    ...f.config,
    publicKeyJwkJson: JSON.stringify(privateJwk),
  });
  assert.equal(privateKeyResult.attestation.status, "rejected");
  assert.deepEqual(privateKeyResult.evidence, {});
});

test("missing configuration is explicitly unconfigured and never grants evidence", async () => {
  const result = await verifyIncomeOperatorQualificationAttestation({});
  assert.equal(result.attestation.status, "not_configured");
  assert.deepEqual(result.evidence, {});

  const partial = await verifyIncomeOperatorQualificationAttestation({
    attestationJson: "{}",
  });
  assert.equal(partial.attestation.status, "rejected");
  assert.deepEqual(partial.evidence, {});
});
