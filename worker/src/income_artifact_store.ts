export type D1ArtifactStatement = {
  bind(...values: unknown[]): D1ArtifactStatement;
  run(): Promise<unknown>;
  first<T = Record<string, unknown>>(columnName?: string): Promise<T | null>;
};
export type D1ArtifactDatabase = {
  prepare(query: string): D1ArtifactStatement;
};

export type CsvArtifact = {
  id: string;
  filename: string;
  downloadUrl: string;
  createdAt: string;
  expiresAt: string;
};

export type StoredCsvArtifact = {
  filename: string;
  content: string;
  contentType: "text/csv; charset=utf-8";
  expiresAt: string;
};

const MAX_CSV_BYTES = 50_000;
const ARTIFACT_TTL_MS = 7 * 24 * 60 * 60 * 1000;

function base64Url(bytes: Uint8Array): string {
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

async function sha256Hex(value: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function safeFilename(value: string): string {
  const withoutExtension = value.toLowerCase().endsWith(".csv") ? value.slice(0, -4) : value;
  const stem = withoutExtension.toLowerCase().normalize("NFKD")
    .replace(/[^a-z0-9]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 48) || "business-leads";
  return stem + ".csv";
}

export async function createCsvArtifact(
  db: D1ArtifactDatabase,
  origin: string,
  requestedFilename: string,
  content: string,
  nowMs = Date.now(),
): Promise<CsvArtifact> {
  if (new TextEncoder().encode(content).byteLength > MAX_CSV_BYTES) {
    throw new Error("CSV deliverable exceeds the 50 KB artifact limit.");
  }
  const parsedOrigin = new URL(origin);
  if (parsedOrigin.protocol !== "https:") {
    throw new Error("Artifact origin must use HTTPS.");
  }
  if (parsedOrigin.username || parsedOrigin.password || parsedOrigin.pathname !== "/" ||
      parsedOrigin.search || parsedOrigin.hash) {
    throw new Error("Artifact origin is invalid.");
  }
  const id = crypto.randomUUID();
  const token = base64Url(crypto.getRandomValues(new Uint8Array(32)));
  const tokenHash = await sha256Hex(token);
  const filename = safeFilename(requestedFilename.replace(/\.csv$/i, ""));
  const createdAt = new Date(nowMs).toISOString();
  const expiresAt = new Date(nowMs + ARTIFACT_TTL_MS).toISOString();
  const contentHash = await sha256Hex(content);
  await db.prepare("DELETE FROM income_artifacts WHERE expires_at <= ?").bind(createdAt).run();
  await db.prepare(
    "INSERT INTO income_artifacts (artifact_id, filename, content_type, content, content_sha256, access_token_sha256, created_at, expires_at) VALUES (?, ?, 'text/csv; charset=utf-8', ?, ?, ?, ?, ?)"
  ).bind(id, filename, content, contentHash, tokenHash, createdAt, expiresAt).run();
  const roundTrip = await readCsvArtifact(db, id, token, nowMs);
  if (!roundTrip || roundTrip.content !== content || roundTrip.filename !== filename) {
    await db.prepare("DELETE FROM income_artifacts WHERE artifact_id = ?").bind(id).run();
    throw new Error("CSV artifact failed its post-write integrity check.");
  }
  return {
    id,
    filename,
    downloadUrl: parsedOrigin.origin + "/v1/artifacts/" + id + "?token=" + encodeURIComponent(token),
    createdAt,
    expiresAt,
  };
}

/** Read a CSV artifact from inside the authenticated Worker after its owner-approved
 * action has passed the registry gate. The public bearer token is intentionally
 * not needed or returned; integrity, type and expiry checks remain mandatory.
 */
export async function readCsvArtifactForOwner(
  db: D1ArtifactDatabase,
  id: string,
  nowMs = Date.now(),
): Promise<StoredCsvArtifact | null> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id)) return null;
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
  const content = String(row.content || "");
  if (new TextEncoder().encode(content).byteLength > MAX_CSV_BYTES ||
      await sha256Hex(content) !== String(row.content_sha256 || "") ||
      row.content_type !== "text/csv; charset=utf-8") {
    return null;
  }
  return {
    filename: safeFilename(String(row.filename || "business-leads")),
    content,
    contentType: "text/csv; charset=utf-8",
    expiresAt,
  };
}

export async function readCsvArtifact(
  db: D1ArtifactDatabase,
  id: string,
  token: string,
  nowMs = Date.now(),
): Promise<StoredCsvArtifact | null> {
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(id) ||
      !/^[A-Za-z0-9_-]{40,48}$/.test(token)) return null;
  const row = await db.prepare(
    "SELECT filename, content_type, content, content_sha256, access_token_sha256, expires_at FROM income_artifacts WHERE artifact_id = ?"
  ).bind(id).first();
  if (!row) return null;
  const expectedTokenHash = String(row.access_token_sha256 || "");
  if (await sha256Hex(token) !== expectedTokenHash) return null;
  const expiresAt = String(row.expires_at || "");
  const expiry = Date.parse(expiresAt);
  if (!Number.isFinite(expiry) || expiry <= nowMs) {
    await db.prepare("DELETE FROM income_artifacts WHERE artifact_id = ?").bind(id).run();
    return null;
  }
  const content = String(row.content || "");
  if (new TextEncoder().encode(content).byteLength > MAX_CSV_BYTES ||
      await sha256Hex(content) !== String(row.content_sha256 || "") ||
      row.content_type !== "text/csv; charset=utf-8") {
    await db.prepare("DELETE FROM income_artifacts WHERE artifact_id = ?").bind(id).run();
    return null;
  }
  const filename = safeFilename(String(row.filename || "business-leads"));
  return { filename, content, contentType: "text/csv; charset=utf-8", expiresAt };
}
