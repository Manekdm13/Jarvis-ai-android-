#!/usr/bin/env node
/**
 * Offline signer for an income-operator qualification manifest.
 * Keep the P-256 private JWK outside the repository and run this only on the
 * independently controlled qualification-authority machine.
 */
import { readFile, writeFile } from "node:fs/promises";
import { webcrypto } from "node:crypto";

const MAX_INPUT_BYTES = 4 * 1024;
const MAX_LIFETIME_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_EVIDENCE_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const ID = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const QUALIFICATION_KEYS = new Set([
  "incomeSearchProviderHealth",
  "incomeSourceReaderQualified",
  "marketplaceOAuthScopesQualified",
  "serviceListingPublishingQualified",
  "businessResearchDeliveryQualified",
  "googleSheetsIntegrationQualified",
  "ownerAuthenticationQualified",
  "ownerDelegationPolicyQualified",
  "dedicatedHostAttested",
  "artifactDeliveryQualified",
  "payoutAdapterQualified",
  "payoutDestinationVerified",
  "androidInstallerQualified",
  "fiverrApiScopesQualified",
]);
const TOP_FIELDS = new Set([
  "schema_version", "owner_id", "issuer_id", "signing_key_id",
  "issued_at_ms", "expires_at_ms", "qualification_evidence",
]);

function canonicalJson(value) {
  if (value === null || typeof value === "string" || typeof value === "boolean") {
    return JSON.stringify(value);
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new Error("Manifest contains a non-finite number.");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (value && typeof value === "object") {
    const object = value;
    return "{" + Object.keys(object).sort().map((key) =>
      JSON.stringify(key) + ":" + canonicalJson(object[key])
    ).join(",") + "}";
  }
  throw new Error("Manifest contains a value that is not canonical JSON.");
}

function validateManifest(manifest) {
  if (!manifest || typeof manifest !== "object" || Array.isArray(manifest)) {
    throw new Error("The unsigned manifest must be a JSON object.");
  }
  const keys = Object.keys(manifest);
  if (keys.length !== TOP_FIELDS.size || keys.some((key) => !TOP_FIELDS.has(key))) {
    throw new Error("The unsigned manifest has unknown or missing fields.");
  }
  if (manifest.schema_version !== 1 ||
      typeof manifest.owner_id !== "string" || !ID.test(manifest.owner_id) ||
      typeof manifest.issuer_id !== "string" || !ID.test(manifest.issuer_id) ||
      typeof manifest.signing_key_id !== "string" || !ID.test(manifest.signing_key_id) ||
      !Number.isSafeInteger(manifest.issued_at_ms) ||
      !Number.isSafeInteger(manifest.expires_at_ms) ||
      !manifest.qualification_evidence || typeof manifest.qualification_evidence !== "object" ||
      Array.isArray(manifest.qualification_evidence)) {
    throw new Error("The unsigned manifest does not match the qualification schema.");
  }
  const now = Date.now();
  if (manifest.issued_at_ms < 0 || manifest.issued_at_ms > now ||
      manifest.expires_at_ms <= now || manifest.expires_at_ms <= manifest.issued_at_ms ||
      manifest.expires_at_ms - manifest.issued_at_ms > MAX_LIFETIME_MS) {
    throw new Error("The qualification manifest lifetime is expired or outside seven days.");
  }
  const entries = Object.entries(manifest.qualification_evidence);
  if (entries.length < 1 || entries.length > QUALIFICATION_KEYS.size) {
    throw new Error("The manifest must include at least one supported qualification.");
  }
  for (const [key, value] of entries) {
    if (!QUALIFICATION_KEYS.has(key) ||
        !value || typeof value !== "object" || Array.isArray(value) ||
        Object.keys(value).length !== 3 ||
        typeof value.evidence_id !== "string" || !ID.test(value.evidence_id) ||
        typeof value.evidence_sha256 !== "string" || !/^[a-f0-9]{64}$/.test(value.evidence_sha256) ||
        !Number.isSafeInteger(value.qualified_at_ms) ||
        value.qualified_at_ms < 0 || value.qualified_at_ms > manifest.issued_at_ms ||
        manifest.issued_at_ms - value.qualified_at_ms > MAX_EVIDENCE_AGE_MS) {
      throw new Error("A qualification evidence entry is malformed, stale, or unsupported.");
    }
  }
}

async function main() {
  const args = process.argv.slice(2);
  if (args.length !== 3) {
    throw new Error("Usage: node scripts/sign_income_operator_qualification.mjs <unsigned-manifest.json> <private-p256-jwk.json> <signed-output.json>");
  }
  const [manifestPath, privateKeyPath, outputPath] = args;
  const [manifestText, privateKeyText] = await Promise.all([
    readFile(manifestPath, "utf8"),
    readFile(privateKeyPath, "utf8"),
  ]);
  if (Buffer.byteLength(manifestText, "utf8") > MAX_INPUT_BYTES) {
    throw new Error("Unsigned manifest exceeds the 4 KB limit.");
  }
  const manifest = JSON.parse(manifestText);
  validateManifest(manifest);

  const jwk = JSON.parse(privateKeyText);
  if (!jwk || jwk.kty !== "EC" || jwk.crv !== "P-256" ||
      typeof jwk.d !== "string" || !jwk.x || !jwk.y ||
      (jwk.key_ops !== undefined &&
        (!Array.isArray(jwk.key_ops) || !jwk.key_ops.includes("sign") ||
          jwk.key_ops.some((operation) => operation !== "sign")))) {
    throw new Error("The signing key must be a private P-256 JWK restricted to signing.");
  }

  const privateKey = await webcrypto.subtle.importKey(
    "jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["sign"]
  );
  const signature = await webcrypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" },
    privateKey,
    Buffer.from(canonicalJson(manifest), "utf8")
  );
  const output = {
    ...manifest,
    signature: Buffer.from(signature).toString("base64url"),
  };
  if (output.signature.length !== 86) {
    throw new Error("Signer returned an unexpected P-256 signature encoding.");
  }
  const serializedOutput = JSON.stringify(output) + "\n";
  if (Buffer.byteLength(serializedOutput, "utf8") > MAX_INPUT_BYTES) {
    throw new Error("Signed qualification manifest exceeds the Worker's 4 KB verification limit.");
  }
  // Exclusive creation and owner-only permissions avoid silently replacing
  // previously signed evidence or making the signed file world-readable.
  await writeFile(outputPath, serializedOutput, {
    flag: "wx",
    mode: 0o600,
  });
  process.stdout.write("Signed qualification manifest written. Private key was not copied or exported.\n");
}

main().catch((error) => {
  process.stderr.write((error instanceof Error ? error.message : "Qualification signing failed.") + "\n");
  process.exitCode = 1;
});
