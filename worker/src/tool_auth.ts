import type { JsonValue } from "./tool_registry.ts";

type AuthDb = {
  prepare(query: string): {
    bind(...values: unknown[]): {
      first<T = Record<string, unknown>>(): Promise<T | null>;
      all<T = Record<string, unknown>>(): Promise<{ results: T[] }>;
      run(): Promise<unknown>;
    };
  };
};

type SignedToolEnvelope = {
  device_id: string;
  action: "tool_execution";
  tool: string;
  input: JsonValue;
  timestamp: number;
  nonce: string;
  signature: string;
};

export type PairedToolAuthResult =
  | { ok: true; deviceId: string; grantedScopes: string[] }
  | { ok: false; status: number; error: string };

function decodeBase64Url(value: string): Uint8Array {
  const normalized = value.replace(/-/g, "+").replace(/_/g, "/");
  const binary = atob(normalized + "=".repeat((4 - normalized.length % 4) % 4));
  return Uint8Array.from(binary, character => character.charCodeAt(0));
}

function derEcdsaToRaw(der: Uint8Array): Uint8Array | null {
  if (der.length < 8 || der[0] !== 0x30) return null;
  let offset = 2;
  if (der[1] & 0x80) {
    const count = der[1] & 0x7f;
    if (count !== 1 || der.length < 3) return null;
    offset = 3;
  }
  if (der[offset++] !== 0x02) return null;
  const rLength = der[offset++];
  const r = der.slice(offset, offset + rLength);
  offset += rLength;
  if (der[offset++] !== 0x02) return null;
  const sLength = der[offset++];
  const s = der.slice(offset, offset + sLength);
  if (r.length > 33 || s.length > 33) return null;
  const raw = new Uint8Array(64);
  raw.set(r.slice(Math.max(0, r.length - 32)), 32 - Math.min(32, r.length));
  raw.set(s.slice(Math.max(0, s.length - 32)), 64 - Math.min(32, s.length));
  return raw;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return Boolean(value && typeof value === "object" && !Array.isArray(value));
}

/** Authenticate a paired Android app; permissions are read only from server-owned D1 rows. */
export async function authenticatePairedToolRequest(
  db: AuthDb,
  value: unknown,
  now = Date.now(),
): Promise<PairedToolAuthResult> {
  if (!isRecord(value) || value.action !== "tool_execution" ||
      typeof value.device_id !== "string" || !/^[A-Za-z0-9._-]{1,64}$/.test(value.device_id) ||
      typeof value.tool !== "string" || !/^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*){1,3}$/.test(value.tool) ||
      !Object.hasOwn(value, "input") || !isRecord(value.input) ||
      typeof value.timestamp !== "number" || !Number.isSafeInteger(value.timestamp) ||
      Math.abs(now - value.timestamp) > 60_000 ||
      typeof value.nonce !== "string" || !/^[A-Za-z0-9_-]{16,96}$/.test(value.nonce) ||
      typeof value.signature !== "string" || value.signature.length > 200) {
    return { ok: false, status: 400, error: "Invalid or stale signed tool request." };
  }

  const envelope = value as unknown as SignedToolEnvelope;
  const active = await db.prepare(
    "SELECT device_id, revoked_at FROM devices WHERE device_id = ?"
  ).bind(envelope.device_id).first();
  if (!active || active.revoked_at) {
    return { ok: false, status: 403, error: "The paired Android device is not registered or has been revoked." };
  }
  const keyRow = await db.prepare(
    "SELECT public_key_jwk FROM device_app_keys WHERE device_id = ? AND revoked_at IS NULL"
  ).bind(envelope.device_id).first();
  if (!keyRow) return { ok: false, status: 403, error: "This Android app is not paired with the device." };

  const signedObject = {
    device_id: envelope.device_id,
    action: envelope.action,
    tool: envelope.tool,
    input: envelope.input,
  };
  const canonical = String(envelope.timestamp) + "." + envelope.nonce + "." + JSON.stringify(signedObject);
  try {
    const jwk = JSON.parse(String(keyRow.public_key_jwk)) as JsonWebKey;
    const publicKey = await crypto.subtle.importKey(
      "jwk", jwk, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"],
    );
    const signature = decodeBase64Url(envelope.signature);
    const raw = signature.length === 64 ? signature : derEcdsaToRaw(signature);
    const signatureBuffer = raw ? new Uint8Array(raw).buffer as ArrayBuffer : null;
    const messageBuffer = new TextEncoder().encode(canonical).buffer as ArrayBuffer;
    if (!signatureBuffer || !await crypto.subtle.verify(
      { name: "ECDSA", hash: "SHA-256" }, publicKey, signatureBuffer, messageBuffer,
    )) return { ok: false, status: 401, error: "Signed tool request signature was rejected." };
  } catch {
    return { ok: false, status: 401, error: "Signed tool request signature was invalid." };
  }

  try {
    await db.prepare(
      "INSERT INTO device_dispatch_nonces (device_id, nonce, created_at) VALUES (?, ?, ?)"
    ).bind(envelope.device_id, envelope.nonce, new Date(now).toISOString()).run();
  } catch {
    return { ok: false, status: 409, error: "Signed tool request nonce was already used." };
  }

  try {
    const permissions = await db.prepare(
      "SELECT scope FROM device_tool_permissions WHERE device_id = ? AND revoked_at IS NULL"
    ).bind(envelope.device_id).all();
    const grantedScopes = (permissions.results || [])
      .map(row => row.scope)
      .filter((scope): scope is string => typeof scope === "string");
    return { ok: true, deviceId: envelope.device_id, grantedScopes };
  } catch {
    // Authorization storage failures must never be interpreted as permission grants.
    return { ok: false, status: 503, error: "Tool permissions are unavailable; execution was not authorized." };
  }
}
