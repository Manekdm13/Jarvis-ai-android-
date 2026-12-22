export type D1ArtifactStatement = {
  bind(...values: unknown[]): D1ArtifactStatement;
  run(): Promise<unknown>;
  first<T = Record<string, unknown>>(columnName?: string): Promise<T | null>;
};
export type D1ArtifactDatabase = { prepare(query: string): D1ArtifactStatement };

export type CsvArtifact = {
  id: string; filename: string; downloadUrl: string; createdAt: string; expiresAt: string;
};
export type StoredIncomeArtifact = {
  filename: string;
  content: string;
  contentType: "text/csv; charset=utf-8" | "text/plain; charset=utf-8";
  expiresAt: string;
};
export type StoredCsvArtifact = StoredIncomeArtifact & { contentType: "text/csv; charset=utf-8" };
export type StoredTextArtifact = StoredIncomeArtifact & { contentType: "text/plain; charset=utf-8" };

const MAX_ARTIFACT_BYTES = 50_000;
const ARTIFACT_TTL_MS = 7 * 24 * 60 * 60 * 1000;
const ARTIFACT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;
const TOKEN = /^[A-Za-z0-9_-]{40,48}$/;
const TYPES = {
  csv: { contentType: "text/csv; charset=utf-8", extension: ".csv", fallback: "business-leads" },
  text: { contentType: "text/plain; charset=utf-8", extension: ".txt", fallback: "written-deliverable" },
} as const;

function base64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}
async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), byte => byte.toString(16).padStart(2, "0")).join("");
}

/** Compare an artifact bearer token to its stored SHA-256 digest without
 * leaking the first differing byte through a variable-time string comparison.
 * Stored digests are generated locally as 64 lowercase hexadecimal characters.
 */
export async function artifactBearerTokenMatchesDigest(
  token: string,
  expectedDigestHex: string,
): Promise<boolean> {
  if (typeof token !== "string" || !/^[a-f0-9]{64}$/.test(expectedDigestHex)) return false;

  const actualDigest = new Uint8Array(
    await crypto.subtle.digest("SHA-256", new TextEncoder().encode(token)),
  );
  const expectedDigest = new Uint8Array(32);
  for (let index = 0; index < expectedDigest.length; index++) {
    expectedDigest[index] = Number.parseInt(expectedDigestHex.slice(index * 2, index * 2 + 2), 16);
  }
  // Cloudflare Workers provides this constant-time extension at runtime;
  // Wrangler's generated Web Crypto declarations may not yet expose the method.
  const cloudflareSubtle = crypto.subtle as SubtleCrypto & {
    timingSafeEqual(left: Uint8Array, right: Uint8Array): boolean;
  };
  return cloudflareSubtle.timingSafeEqual(actualDigest, expectedDigest);
}
function safeFilename(value: string, kind: "csv" | "text"): string {
  const extension = TYPES[kind].extension;
  const withoutExtension = value.toLowerCase().endsWith(extension) ? value.slice(0, -extension.length) : value;
  const stem = withoutExtension.toLowerCase().normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || TYPES[kind].fallback;
  return stem + extension;
}
function validOrigin(origin: string): URL {
  const parsed = new URL(origin);
  if (parsed.protocol !== "https:" || parsed.username || parsed.password ||
      parsed.pathname !== "/" || parsed.search || parsed.hash) throw new Error("Artifact origin must be a clean HTTPS origin.");
  return parsed;
}

async function createArtifact(
  db: D1ArtifactDatabase, origin: string, requestedFilename: string, content: string,
  kind: "csv" | "text", nowMs = Date.now(),
): Promise<CsvArtifact> {
  const bytes = new TextEncoder().encode(content);
  if (bytes.byteLength < 1 || bytes.byteLength > MAX_ARTIFACT_BYTES) {
    throw new Error("Deliverable must be non-empty and no larger than the 50 KB artifact limit.");
  }
  if (kind === "text" && /\u0000/.test(content)) throw new Error("Text deliverables must not contain NUL bytes.");
  const parsedOrigin = validOrigin(origin);
  const id = crypto.randomUUID();
  const token = base64Url(crypto.getRandomValues(new Uint8Array(32)));
  const tokenHash = await sha256Hex(token);
  const filename = safeFilename(requestedFilename, kind);
  const createdAt = new Date(nowMs).toISOString();
  const expiresAt = new Date(nowMs + ARTIFACT_TTL_MS).toISOString();
  const contentHash = await sha256Hex(content);
  await db.prepare("DELETE FROM income_artifacts WHERE expires_at <= ?").bind(createdAt).run();
  await db.prepare(
    "INSERT INTO income_artifacts (artifact_id, filename, content_type, content, content_sha256, access_token_sha256, created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
  ).bind(id, filename, TYPES[kind].contentType, content, contentHash, tokenHash, createdAt, expiresAt).run();
  const roundTrip = await readIncomeArtifact(db, id, token, nowMs);
  if (!roundTrip || roundTrip.content !== content || roundTrip.filename !== filename ||
      roundTrip.contentType !== TYPES[kind].contentType) {
    await db.prepare("DELETE FROM income_artifacts WHERE artifact_id = ?").bind(id).run();
    throw new Error("Income artifact failed its post-write integrity check.");
  }
  return { id, filename, downloadUrl: parsedOrigin.origin + "/v1/artifacts/" + id + "?token=" + encodeURIComponent(token), createdAt, expiresAt };
}

export function createCsvArtifact(db: D1ArtifactDatabase, origin: string, filename: string, content: string, nowMs = Date.now()) {
  return createArtifact(db, origin, filename, content, "csv", nowMs);
}
export function createTextArtifact(db: D1ArtifactDatabase, origin: string, filename: string, content: string, nowMs = Date.now()) {
  return createArtifact(db, origin, filename, content, "text", nowMs);
}

async function readArtifactRow(db: D1ArtifactDatabase, id: string, nowMs: number) {
  if (!ARTIFACT_ID.test(id)) return null;
  const row = await db.prepare(
    "SELECT filename, content_type, content, content_sha256, expires_at FROM income_artifacts WHERE artifact_id = ?"
  ).bind(id).first();
  if (!row) return null;
  const expiresAt = String(row.expires_at || "");
  const expiry = Date.parse(expiresAt);
  if (!Number.isFinite(expiry) || expiry <= nowMs) {
    await db.prepare("DELETE FROM income_artifacts WHERE artifact_id = ?").bind(id).run();
    return null;
  }
  const contentType = row.content_type;
  const kind = contentType === TYPES.csv.contentType ? "csv" :
    contentType === TYPES.text.contentType ? "text" : null;
  if (!kind) return null;
  const content = String(row.content || "");
  if (new TextEncoder().encode(content).byteLength > MAX_ARTIFACT_BYTES ||
      await sha256Hex(content) !== String(row.content_sha256 || "")) return null;
  const filename = safeFilename(String(row.filename || ""), kind);
  if (filename !== row.filename) return null;
  if (kind === "text" && /\u0000/.test(content)) return null;
  return { filename, content, contentType: TYPES[kind].contentType, expiresAt } satisfies StoredIncomeArtifact;
}

/** Read after an owner-approved action has passed the registry gate. No bearer token is exposed. */
export async function readIncomeArtifactForOwner(db: D1ArtifactDatabase, id: string, nowMs = Date.now()) {
  return readArtifactRow(db, id, nowMs);
}
export async function readCsvArtifactForOwner(db: D1ArtifactDatabase, id: string, nowMs = Date.now()): Promise<StoredCsvArtifact | null> {
  const artifact = await readArtifactRow(db, id, nowMs);
  return artifact?.contentType === TYPES.csv.contentType ? artifact as StoredCsvArtifact : null;
}
export async function readIncomeArtifact(db: D1ArtifactDatabase, id: string, token: string, nowMs = Date.now()) {
  if (!ARTIFACT_ID.test(id) || !TOKEN.test(token)) return null;
  const row = await db.prepare(
    "SELECT access_token_sha256 FROM income_artifacts WHERE artifact_id = ?"
  ).bind(id).first();
  if (!row || !await artifactBearerTokenMatchesDigest(token, String(row.access_token_sha256 || ""))) return null;
  return readArtifactRow(db, id, nowMs);
}
export async function readCsvArtifact(db: D1ArtifactDatabase, id: string, token: string, nowMs = Date.now()): Promise<StoredCsvArtifact | null> {
  const artifact = await readIncomeArtifact(db, id, token, nowMs);
  return artifact?.contentType === TYPES.csv.contentType ? artifact as StoredCsvArtifact : null;
}
