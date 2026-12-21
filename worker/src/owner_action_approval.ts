import type { OwnerActionApproval } from "./tool_registry.ts";

export interface OwnerApprovalVerificationEnv {
  JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK?: string;
  JARVIS_OWNER_APPROVAL_OWNER_ID?: string;
  JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID?: string;
}

const ENVELOPE_FIELDS = [
  "schema_version", "owner_id", "device_id", "signing_key_id", "approval_id",
  "tool_name", "input", "issued_at_ms", "expires_at_ms", "signature",
] as const;
const MAX_APPROVAL_LIFETIME_MS = 2 * 60 * 1000;
const MAX_INPUT_BYTES = 12_000;
const MAX_DEPTH = 12;

function fail(message: string): never {
  throw new Error(message);
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value) &&
    (Object.getPrototypeOf(value) === Object.prototype || Object.getPrototypeOf(value) === null));
}

/** Canonical JSON shared with Android's JarvisOwnerApprovalCanonicalizer. */
export function canonicalOwnerApprovalJson(value: unknown, depth = 0): string {
  if (depth > MAX_DEPTH) return fail("Owner approval input is nested too deeply.");
  if (value === null) return "null";
  if (typeof value === "string" || typeof value === "boolean") return JSON.stringify(value);
  if (typeof value === "number") {
    if (!Number.isSafeInteger(value)) return fail("Owner approval JSON numbers must be safe integers.");
    return JSON.stringify(value);
  }
  if (Array.isArray(value)) {
    if (value.length > 64) return fail("Owner approval arrays exceed the supported item limit.");
    return "[" + value.map(item => canonicalOwnerApprovalJson(item, depth + 1)).join(",") + "]";
  }
  if (isRecord(value)) {
    const keys = Object.keys(value);
    if (keys.length > 64) return fail("Owner approval objects exceed the supported field limit.");
    return "{" + keys.sort().map(key =>
      JSON.stringify(key) + ":" + canonicalOwnerApprovalJson(value[key], depth + 1)
    ).join(",") + "}";
  }
  return fail("Owner approval input contains an unsupported JSON value.");
}

function decodeCanonicalBase64Url(value: string): Uint8Array {
  if (!/^[A-Za-z0-9_-]+$/.test(value)) return fail("Owner approval signature encoding is invalid.");
  const standard = value.replace(/-/g, "+").replace(/_/g, "/");
  let binary: string;
  try {
    binary = atob(standard + "=".repeat((4 - standard.length % 4) % 4));
  } catch {
    return fail("Owner approval signature encoding is invalid.");
  }
  const bytes = Uint8Array.from(binary, character => character.charCodeAt(0));
  let encoded = "";
  for (const byte of bytes) encoded += String.fromCharCode(byte);
  const canonical = btoa(encoded).replace(/=/g, "").replace(/\+/g, "-").replace(/\//g, "_");
  if (canonical !== value) return fail("Owner approval signature encoding is not canonical.");
  return bytes;
}

/** Convert strict ASN.1 DER ECDSA to WebCrypto's 64-byte IEEE-P1363 form. */
export function canonicalDerEcdsaToP1363(der: Uint8Array): Uint8Array {
  if (der.length < 8 || der.length > 72 || der[0] !== 0x30 || der[1] !== der.length - 2) {
    return fail("Owner approval signature is not a canonical P-256 DER sequence.");
  }
  let offset = 2;
  const components: Uint8Array[] = [];
  for (let component = 0; component < 2; component++) {
    if (offset + 2 > der.length || der[offset] !== 0x02) {
      return fail("Owner approval signature has an invalid DER integer.");
    }
    const length = der[offset + 1];
    offset += 2;
    if (length < 1 || length > 33 || offset + length > der.length) {
      return fail("Owner approval signature has an invalid DER integer length.");
    }
    const integer = der.slice(offset, offset + length);
    offset += length;
    if ((integer[0] & 0x80) !== 0 ||
        (length > 1 && integer[0] === 0 && (integer[1] & 0x80) === 0) ||
        (length === 33 && (integer[0] !== 0 || (integer[1] & 0x80) === 0)) ||
        integer.every(byte => byte === 0)) {
      return fail("Owner approval signature contains a non-canonical DER integer.");
    }
    const magnitude = length === 33 ? integer.slice(1) : integer;
    if (magnitude.length > 32) return fail("Owner approval signature integer exceeds P-256 width.");
    const padded = new Uint8Array(32);
    padded.set(magnitude, 32 - magnitude.length);
    components.push(padded);
  }
  if (offset !== der.length) return fail("Owner approval signature has trailing DER data.");
  const raw = new Uint8Array(64);
  raw.set(components[0], 0);
  raw.set(components[1], 32);
  return raw;
}

function isCanonicalP256Coordinate(value: unknown): value is string {
  if (typeof value !== "string" || !/^[A-Za-z0-9_-]{43}$/.test(value)) return false;
  try {
    return decodeCanonicalBase64Url(value).byteLength === 32;
  } catch {
    return false;
  }
}

function safeString(value: unknown, pattern: RegExp, label: string): string {
  if (typeof value !== "string" || !pattern.test(value)) return fail("Owner approval " + label + " is invalid.");
  return value;
}

export async function verifyOwnerActionApprovalEnvelope(
  env: OwnerApprovalVerificationEnv,
  value: unknown,
  authenticatedDeviceId: string,
  nowMillis = Date.now(),
): Promise<OwnerActionApproval> {
  if (!isRecord(value)) return fail("Owner approval envelope must be a JSON object.");
  if (Object.keys(value).sort().join("|") !== [...ENVELOPE_FIELDS].sort().join("|")) {
    return fail("Owner approval envelope has missing or unsupported fields.");
  }

  const ownerId = safeString(env.JARVIS_OWNER_APPROVAL_OWNER_ID, /^[A-Za-z0-9._:-]{3,96}$/, "owner configuration");
  const signingKeyId = safeString(env.JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID, /^[A-Za-z0-9._:-]{3,128}$/, "key configuration");
  const expectedDeviceId = safeString(authenticatedDeviceId, /^[A-Za-z0-9._-]{1,64}$/, "authenticated device ID");
  const approvedDeviceId = safeString(value.device_id, /^[A-Za-z0-9._-]{1,64}$/, "paired device ID");
  if (value.schema_version !== 1 || value.owner_id !== ownerId || value.signing_key_id !== signingKeyId) {
    return fail("Owner approval schema or pinned identity does not match.");
  }
  if (approvedDeviceId !== expectedDeviceId) {
    return fail("Owner approval is bound to a different paired device.");
  }
  const approvalId = safeString(value.approval_id, /^[A-Za-z0-9._:-]{8,96}$/, "ID");
  const toolName = safeString(value.tool_name, /^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*){1,4}$/, "tool name");
  if (!isRecord(value.input)) return fail("Owner approval input must be a JSON object.");
  if (!Number.isSafeInteger(value.issued_at_ms) || !Number.isSafeInteger(value.expires_at_ms)) {
    return fail("Owner approval timestamps must be safe integers.");
  }
  const issuedAt = value.issued_at_ms as number;
  const expiresAt = value.expires_at_ms as number;
  if (!Number.isSafeInteger(nowMillis) || issuedAt > nowMillis + 30_000 ||
      issuedAt < nowMillis - MAX_APPROVAL_LIFETIME_MS ||
      expiresAt <= nowMillis || expiresAt <= issuedAt ||
      expiresAt - issuedAt > MAX_APPROVAL_LIFETIME_MS ||
      expiresAt > nowMillis + MAX_APPROVAL_LIFETIME_MS) {
    return fail("Owner approval is expired, not yet valid, or exceeds the two-minute lifetime.");
  }

  const inputCanonical = canonicalOwnerApprovalJson(value.input);
  if (new TextEncoder().encode(inputCanonical).byteLength > MAX_INPUT_BYTES) {
    return fail("Owner approval input exceeds the supported size limit.");
  }

  const jwkText = env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK;
  if (typeof jwkText !== "string" || jwkText.length > 4096) {
    return fail("Pinned owner approval public key is not configured.");
  }
  let jwk: JsonWebKey;
  try {
    jwk = JSON.parse(jwkText) as JsonWebKey;
  } catch {
    return fail("Pinned owner approval public key configuration is invalid JSON.");
  }
  const keyRecord = jwk as JsonWebKey & {
    kid?: string; alg?: string; use?: string; d?: string;
    ext?: boolean; key_ops?: unknown;
  };
  const allowedJwkFields = new Set(["kty", "crv", "x", "y", "kid", "alg", "use", "ext", "key_ops"]);
  const hasUnsupportedJwkField = Object.keys(keyRecord).some(field => !allowedJwkFields.has(field));
  const keyOperationsValid = keyRecord.key_ops === undefined ||
    (Array.isArray(keyRecord.key_ops) && keyRecord.key_ops.length === 1 && keyRecord.key_ops[0] === "verify");
  if (hasUnsupportedJwkField ||
      keyRecord.kty !== "EC" || keyRecord.crv !== "P-256" ||
      !isCanonicalP256Coordinate(keyRecord.x) || !isCanonicalP256Coordinate(keyRecord.y) ||
      keyRecord.kid !== signingKeyId || keyRecord.alg !== "ES256" || keyRecord.use !== "sig" ||
      keyRecord.d !== undefined || (keyRecord.ext !== undefined && keyRecord.ext !== true) ||
      !keyOperationsValid) {
    return fail("Pinned owner approval key must be the exact public P-256 ES256 verification key for the pinned signing-key ID.");
  }

  const signatureText = safeString(value.signature, /^[A-Za-z0-9_-]{16,128}$/, "signature");
  const der = decodeCanonicalBase64Url(signatureText);
  const p1363 = canonicalDerEcdsaToP1363(der);
  const unsigned = Object.fromEntries(ENVELOPE_FIELDS
    .filter(field => field !== "signature")
    .map(field => [field, value[field]]));
  const signingBytes = new TextEncoder().encode(canonicalOwnerApprovalJson(unsigned));
  let publicKey: CryptoKey;
  try {
    publicKey = await crypto.subtle.importKey(
      "jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"],
    );
  } catch {
    return fail("Pinned owner approval public key could not be imported.");
  }
  // Copy into owned ArrayBuffers so TypeScript and Web Crypto cannot treat the
  // backing storage as SharedArrayBuffer-backed ArrayBufferLike views.
  const signatureBuffer = new ArrayBuffer(p1363.byteLength);
  new Uint8Array(signatureBuffer).set(p1363);
  const signingBuffer = new ArrayBuffer(signingBytes.byteLength);
  new Uint8Array(signingBuffer).set(signingBytes);
  let valid = false;
  try {
    valid = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, publicKey, signatureBuffer, signingBuffer);
  } catch {
    valid = false;
  }
  if (!valid) return fail("Owner approval signature verification failed.");

  return { approvalId, toolName, inputCanonical, expiresAt };
}
