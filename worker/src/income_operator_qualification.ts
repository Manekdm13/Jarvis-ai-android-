import {
  INCOME_OPERATOR_QUALIFICATION_KEYS,
  type IncomeOperatorQualificationAttestationLoad,
  type IncomeOperatorQualificationKey,
} from "./income_operator_readiness.ts";

const MAX_ATTESTATION_BYTES = 4 * 1024;
const MAX_ATTESTATION_LIFETIME_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_EVIDENCE_AGE_MS = 7 * 24 * 60 * 60 * 1000;
const SIGNATURE_BYTES = 64;
const SIGNATURE_TEXT_LENGTH = 86;
const SHA256 = /^[a-f0-9]{64}$/;
const IDENTIFIER = /^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/;
const BASE64URL = /^[A-Za-z0-9_-]+$/;

const FIELDS = new Set([
  "schema_version",
  "owner_id",
  "issuer_id",
  "signing_key_id",
  "issued_at_ms",
  "expires_at_ms",
  "qualification_evidence",
  "signature",
]);
const EVIDENCE_FIELDS = new Set([
  "evidence_id",
  "evidence_sha256",
  "qualified_at_ms",
]);

function canonicalJson(value: unknown): string {
  if (value === null || typeof value === "string" || typeof value === "boolean") {
    const encoded = JSON.stringify(value);
    if (typeof encoded !== "string") throw new Error("Value is not JSON serializable.");
    return encoded;
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) throw new Error("Non-finite JSON number.");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) return "[" + value.map(canonicalJson).join(",") + "]";
  if (typeof value === "object") {
    const object = value as Record<string, unknown>;
    return "{" + Object.keys(object).sort().map((key) =>
      JSON.stringify(key) + ":" + canonicalJson(object[key])
    ).join(",") + "}";
  }
  throw new Error("Unsupported qualification attestation value.");
}

function copyToArrayBuffer(bytes: Uint8Array): ArrayBuffer {
  const buffer = new ArrayBuffer(bytes.byteLength);
  new Uint8Array(buffer).set(bytes);
  return buffer;
}

function decodeCanonicalSignature(value: unknown): Uint8Array {
  if (typeof value !== "string" || value.length !== SIGNATURE_TEXT_LENGTH ||
      !BASE64URL.test(value)) throw new Error("Qualification signature encoding is invalid.");
  const padded = value.replace(/-/g, "+").replace(/_/g, "/") + "==";
  const binary = atob(padded);
  const bytes = Uint8Array.from(binary, (character) => character.charCodeAt(0));
  const encoded = btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
  if (bytes.length !== SIGNATURE_BYTES || encoded !== value) {
    throw new Error("Qualification signature is not canonical P-256 encoding.");
  }
  return bytes;
}

function validatePublicJwk(value: unknown): JsonWebKey {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    throw new Error("Pinned qualification public key is missing.");
  }
  const jwk = value as Record<string, unknown>;
  const allowed = new Set(["kty", "crv", "x", "y", "ext", "key_ops", "alg"]);
  if (Object.keys(jwk).some((key) => !allowed.has(key)) ||
      jwk.kty !== "EC" || jwk.crv !== "P-256" ||
      typeof jwk.x !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(jwk.x) ||
      typeof jwk.y !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(jwk.y) ||
      jwk.d !== undefined ||
      (jwk.ext !== undefined && jwk.ext !== true) ||
      (jwk.alg !== undefined && jwk.alg !== "ES256") ||
      (jwk.key_ops !== undefined &&
        (!Array.isArray(jwk.key_ops) || !jwk.key_ops.includes("verify") ||
          jwk.key_ops.some((operation) => operation !== "verify")))) {
    throw new Error("Pinned qualification public key must be a public P-256 verify-only key.");
  }
  return jwk as JsonWebKey;
}

function emptyLoad(status: "not_configured" | "rejected"): IncomeOperatorQualificationAttestationLoad {
  return {
    evidence: {},
    attestation: {
      status,
      issuerId: null,
      signingKeyId: null,
      issuedAt: null,
      expiresAt: null,
      qualifiedCapabilities: [],
      evidenceReferences: [],
    },
  };
}

/**
 * Accepts only a detached P-256 signature from an independently pinned issuer.
 * The private qualification key must remain outside the Worker. Missing or
 * invalid configuration returns no qualification evidence and therefore cannot
 * promote any wired tool to production-qualified.
 */
export async function verifyIncomeOperatorQualificationAttestation(input: {
  attestationJson?: string;
  publicKeyJwkJson?: string;
  expectedOwnerId?: string;
  authenticatedDeviceId?: string;
  expectedIssuerId?: string;
  expectedSigningKeyId?: string;
  nowMs?: number;
}): Promise<IncomeOperatorQualificationAttestationLoad> {
  const configuredValues = [
    input.attestationJson,
    input.publicKeyJwkJson,
    input.expectedOwnerId,
    input.authenticatedDeviceId,
    input.expectedIssuerId,
    input.expectedSigningKeyId,
  ];
  if (configuredValues.every((value) => !value)) return emptyLoad("not_configured");
  if (configuredValues.some((value) => typeof value !== "string" || !value.trim())) {
    return emptyLoad("rejected");
  }

  try {
    const raw = input.attestationJson!;
    if (new TextEncoder().encode(raw).byteLength > MAX_ATTESTATION_BYTES ||
        new TextEncoder().encode(input.publicKeyJwkJson!).byteLength > 2 * 1024) {
      throw new Error("Qualification attestation or pinned public key exceeds its byte budget.");
    }
    const parsed: unknown = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) {
      throw new Error("Qualification attestation must be an object.");
    }
    const manifest = parsed as Record<string, unknown>;
    if (Object.keys(manifest).length !== FIELDS.size ||
        Object.keys(manifest).some((key) => !FIELDS.has(key))) {
      throw new Error("Qualification attestation has unknown or missing fields.");
    }
    if (manifest.schema_version !== 1 || typeof manifest.schema_version !== "number") {
      throw new Error("Qualification attestation schema version is invalid.");
    }
    if (typeof input.expectedOwnerId !== "string" ||
        typeof input.authenticatedDeviceId !== "string" ||
        input.expectedOwnerId !== input.authenticatedDeviceId ||
        manifest.owner_id !== input.expectedOwnerId ||
        manifest.owner_id !== input.authenticatedDeviceId ||
        manifest.issuer_id !== input.expectedIssuerId ||
        manifest.signing_key_id !== input.expectedSigningKeyId) {
      throw new Error("Qualification attestation owner does not match the authenticated primary device and pinned issuer.");
    }
    if (typeof manifest.owner_id !== "string" || !IDENTIFIER.test(manifest.owner_id) ||
        typeof manifest.issuer_id !== "string" || !IDENTIFIER.test(manifest.issuer_id) ||
        typeof manifest.signing_key_id !== "string" || !IDENTIFIER.test(manifest.signing_key_id)) {
      throw new Error("Qualification attestation identity fields are malformed.");
    }

    const issuedAt = manifest.issued_at_ms;
    const expiresAt = manifest.expires_at_ms;
    const nowMs = input.nowMs ?? Date.now();
    if (typeof nowMs !== "number" || !Number.isSafeInteger(nowMs) ||
        typeof issuedAt !== "number" || !Number.isSafeInteger(issuedAt) ||
        typeof expiresAt !== "number" || !Number.isSafeInteger(expiresAt) ||
        issuedAt < 0 || issuedAt > nowMs || expiresAt <= nowMs ||
        expiresAt <= issuedAt || expiresAt - issuedAt > MAX_ATTESTATION_LIFETIME_MS) {
      throw new Error("Qualification attestation is expired or outside its bounded lifetime.");
    }

    const evidence = manifest.qualification_evidence;
    if (!evidence || typeof evidence !== "object" || Array.isArray(evidence)) {
      throw new Error("Qualification evidence map is missing.");
    }
    const evidenceMap = evidence as Record<string, unknown>;
    const allowedKeys = new Set<string>(INCOME_OPERATOR_QUALIFICATION_KEYS);
    const entries = Object.entries(evidenceMap);
    if (entries.length < 1 || entries.length > allowedKeys.size ||
        entries.some(([key]) => !allowedKeys.has(key))) {
      throw new Error("Qualification evidence contains an unknown or empty capability set.");
    }

    const evidenceReferences: IncomeOperatorQualificationAttestationLoad["attestation"]["evidenceReferences"] = [];
    const qualificationEvidence: Partial<Record<IncomeOperatorQualificationKey, true>> = {};
    for (const [key, rawEntry] of entries) {
      if (!rawEntry || typeof rawEntry !== "object" || Array.isArray(rawEntry)) {
        throw new Error("Qualification evidence record is malformed.");
      }
      const entry = rawEntry as Record<string, unknown>;
      if (Object.keys(entry).length !== EVIDENCE_FIELDS.size ||
          Object.keys(entry).some((field) => !EVIDENCE_FIELDS.has(field)) ||
          typeof entry.evidence_id !== "string" || !IDENTIFIER.test(entry.evidence_id) ||
          typeof entry.evidence_sha256 !== "string" || !SHA256.test(entry.evidence_sha256) ||
          typeof entry.qualified_at_ms !== "number" || !Number.isSafeInteger(entry.qualified_at_ms) ||
          entry.qualified_at_ms < 0 || entry.qualified_at_ms > issuedAt ||
          issuedAt - entry.qualified_at_ms > MAX_EVIDENCE_AGE_MS) {
        throw new Error("Qualification evidence record is incomplete, stale, or invalid.");
      }
      qualificationEvidence[key as IncomeOperatorQualificationKey] = true;
      evidenceReferences.push({
        qualification: key as IncomeOperatorQualificationKey,
        evidenceId: entry.evidence_id,
        evidenceSha256: entry.evidence_sha256,
        qualifiedAt: new Date(entry.qualified_at_ms).toISOString(),
      });
    }

    const unsigned = { ...manifest };
    delete unsigned.signature;
    const signatureBytes = decodeCanonicalSignature(manifest.signature);
    const jwk = validatePublicJwk(JSON.parse(input.publicKeyJwkJson!));
    const publicKey = await crypto.subtle.importKey(
      "jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]
    );
    const payload = new TextEncoder().encode(canonicalJson(unsigned));
    const signatureValid = await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" },
      publicKey,
      copyToArrayBuffer(signatureBytes),
      copyToArrayBuffer(payload),
    );
    if (!signatureValid) throw new Error("Qualification attestation signature verification failed.");

    const keys = Object.keys(qualificationEvidence).sort() as IncomeOperatorQualificationKey[];
    return {
      evidence: qualificationEvidence,
      attestation: {
        status: "verified",
        issuerId: manifest.issuer_id as string,
        signingKeyId: manifest.signing_key_id as string,
        issuedAt: new Date(issuedAt).toISOString(),
        expiresAt: new Date(expiresAt).toISOString(),
        qualifiedCapabilities: keys,
        evidenceReferences: evidenceReferences.sort((a, b) =>
          a.qualification.localeCompare(b.qualification)),
      },
    };
  } catch {
    return emptyLoad("rejected");
  }
}

/** Canonical signing bytes helper for the offline qualification signer and tests. */
export function canonicalIncomeOperatorQualificationPayload(
  manifest: Record<string, unknown>,
): Uint8Array {
  const unsigned = { ...manifest };
  delete unsigned.signature;
  return new TextEncoder().encode(canonicalJson(unsigned));
}
