import http from "node:http";
import https from "node:https";
import { readFileSync } from "node:fs";
import { createHash, timingSafeEqual } from "node:crypto";
import { resolve } from "node:path";
import { pathToFileURL } from "node:url";
import { randomUUID } from "node:crypto";
import { validateWorkerOidcConfig } from "./oidc-config.mjs";
import { fetchPinnedHttps } from "./pinned-fetch.mjs";
import { createNonceStore } from "./nonce-store.mjs";

const MAX_REQUEST_BYTES = 8 * 1024;
const MAX_RESPONSE_BYTES = 1024 * 1024;
const BEARER_TOKEN_PATTERN = /^[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+$/;
const REQUEST_NONCE_PATTERN = /^[a-f0-9]{32,128}$/;
const OIDC_JTI_PATTERN = /^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i;

class RequestBodyError extends Error {
  constructor(message, status) { super(message); this.status = status; }
}

async function readBody(request) {
  const declared = request.headers["content-length"];
  if (declared !== undefined && (!/^\d+$/.test(String(declared)) || Number(declared) > MAX_REQUEST_BYTES)) {
    throw new RequestBodyError("Request body too large", 413);
  }
  const chunks = [];
  let size = 0;
  for await (const chunk of request) {
    size += chunk.length;
    if (size > MAX_REQUEST_BYTES) throw new RequestBodyError("Request body too large", 413);
    chunks.push(chunk);
  }
  return Buffer.concat(chunks, size);
}

function validateSourceUrl(value) {
  let target;
  try { target = new URL(value); } catch { throw new Error("Invalid source URL"); }
  const hostname = target.hostname.toLowerCase();
  const ipv4Parts = hostname.split(".");
  const isIpv4Literal = ipv4Parts.length === 4 && ipv4Parts.every((part) => /^[0-9]{1,3}$/.test(part));
  const reserved = ["localhost", "local", "localdomain", "internal", "intranet", "test", "invalid", "example", "onion", "home.arpa", "arpa", "alt", "corp", "lan", "home", "private"];
  if (target.protocol !== "https:" || target.username || target.password ||
      (target.port !== "" && target.port !== "443") || !hostname.includes(".") ||
      hostname.endsWith(".") || hostname.length > 253 ||
      hostname.includes(":") || isIpv4Literal ||
      reserved.some((suffix) => hostname === suffix || hostname.endsWith("." + suffix))) {
    throw new Error("Only public HTTPS hostnames on port 443 can be read");
  }
  return target;
}

function sendJson(response, status, value) {
  if (response.destroyed || response.writableEnded) return;
  const body = Buffer.from(JSON.stringify(value));
  try {
    response.writeHead(status, {
      "content-type": "application/json; charset=utf-8",
      "content-length": String(body.length),
      "cache-control": "no-store",
      "connection": "close",
      "x-content-type-options": "nosniff",
    });
    response.end(body);
  } catch {
    try { response.destroy(); } catch { /* Client already disconnected. */ }
  }
}

function createDefaultWorkerVerifier() {
  const config = validateWorkerOidcConfig({
    issuer: process.env.OFFICIAL_PAGE_EGRESS_OIDC_ISSUER,
    audience: process.env.OFFICIAL_PAGE_EGRESS_OIDC_AUDIENCE,
    workerId: process.env.OFFICIAL_PAGE_EGRESS_OIDC_WORKER_ID,
  });
  let verifierPromise;
  return async (token) => {
    if (!verifierPromise) {
      verifierPromise = import("./oidc-auth.mjs").then(({ createPinnedJwksFetcher, createWorkerOidcVerifier }) =>
        createWorkerOidcVerifier({
          ...config,
          fetchImpl: createPinnedJwksFetcher({ issuer: config.issuer }),
        })
      );
    }
    return (await verifierPromise)(token);
  };
}

function normalizeTlsOptions(options) {
  if (!options || !Buffer.isBuffer(options.key) || !options.key.length ||
      !Buffer.isBuffer(options.cert) || !options.cert.length ||
      !Buffer.isBuffer(options.ca) || !options.ca.length ||
      typeof options.clientCertSha256 !== "string") {
    throw new Error("HTTPS+mTLS requires origin key, origin certificate, client CA, and pinned client certificate fingerprint");
  }
  const fingerprint = options.clientCertSha256.replaceAll(":", "").toLowerCase();
  if (!/^[a-f0-9]{64}$/.test(fingerprint)) {
    throw new Error("HTTPS+mTLS client certificate fingerprint must be a SHA-256 hex digest");
  }
  return {
    key: options.key,
    cert: options.cert,
    ca: options.ca,
    expectedClientFingerprint: Buffer.from(fingerprint, "hex"),
  };
}

function loadTlsOptionsFromSystemdCredentials() {
  const directory = process.env.CREDENTIALS_DIRECTORY;
  if (typeof directory !== "string" || directory.length < 1) {
    throw new Error("systemd CREDENTIALS_DIRECTORY is required for HTTPS+mTLS");
  }
  const read = (name) => readFileSync(resolve(directory, name));
  return {
    cert: read("origin.crt"),
    key: read("origin.key"),
    ca: read("client-ca.crt"),
    clientCertSha256: read("client-cert.sha256").toString("utf8").trim(),
  };
}

export function createEgressServer({
  verifyWorkerToken: providedVerifier,
  fetchPage = fetchPinnedHttps,
  clock = Date.now,
  concurrencyLimit = 8,
  nonceStoreFile = process.env.OFFICIAL_PAGE_EGRESS_NONCE_STORE_FILE,
  tlsOptions,
  allowInsecureTestTransport = false,
} = {}) {
  const tlsConfig = tlsOptions ? normalizeTlsOptions(tlsOptions) : null;
  if (!tlsConfig && !allowInsecureTestTransport) {
    throw new Error("HTTPS+mTLS credentials are mandatory for the egress service");
  }
  if (tlsConfig && allowInsecureTestTransport) {
    throw new Error("Insecure test transport cannot be combined with HTTPS+mTLS");
  }
  if (allowInsecureTestTransport && process.env.NODE_ENV === "production") {
    throw new Error("Insecure test transport is forbidden in production");
  }
  const verifyWorkerToken = providedVerifier ?? createDefaultWorkerVerifier();
  if (typeof verifyWorkerToken !== "function") {
    throw new Error("Cloudflare Worker OIDC verification is required");
  }
  if (!Number.isInteger(concurrencyLimit) || concurrencyLimit < 1 || concurrencyLimit > 32) {
    throw new Error("Invalid egress concurrency limit");
  }
  const nonceStorePromise = createNonceStore(nonceStoreFile, clock);
  let active = 0;

  const requestHandler = async (request, response) => {
    const requestId = randomUUID();
    const started = clock();
    const upstreamController = new AbortController();
    const abortForClientDisconnect = () => {
      if (!upstreamController.signal.aborted) {
        upstreamController.abort(new Error("Worker client disconnected"));
      }
    };
    const onResponseClose = () => {
      if (!response.writableEnded) abortForClientDisconnect();
    };
    let hostname = null;
    if (request.method === "GET" && request.url === "/healthz") {
      try {
        const store = await nonceStorePromise;
        if (!store.healthy) throw new Error("Replay store is unhealthy");
        sendJson(response, 200, { status: "ok" });
      } catch { sendJson(response, 503, { status: "unavailable" }); }
      return;
    }
    if (request.url !== "/v1/read") {
      sendJson(response, 404, { error: "Not found", requestId });
      return;
    }
    if (request.method !== "POST") {
      sendJson(response, 405, { error: "Method not allowed", requestId });
      return;
    }
    if (String(request.headers["content-type"] || "").split(";", 1)[0].trim().toLowerCase() !== "application/json") {
      sendJson(response, 415, { error: "Unsupported media type", requestId });
      return;
    }

    const authorization = request.headers.authorization;
    const bearerToken = typeof authorization === "string" && authorization.startsWith("Bearer ")
      ? authorization.slice(7)
      : null;
    const nonce = request.headers["x-jarvis-request-nonce"];
    if (typeof bearerToken !== "string" || bearerToken.length > 8_192 ||
        !BEARER_TOKEN_PATTERN.test(bearerToken) ||
        typeof nonce !== "string" || !REQUEST_NONCE_PATTERN.test(nonce)) {
      sendJson(response, 401, { error: "Unauthorized", requestId });
      return;
    }
    let verifiedClaims;
    try { verifiedClaims = await verifyWorkerToken(bearerToken); }
    catch {
      sendJson(response, 401, { error: "Unauthorized", requestId });
      return;
    }
    const tokenJti = verifiedClaims?.jti;
    if (typeof tokenJti !== "string" || !OIDC_JTI_PATTERN.test(tokenJti)) {
      sendJson(response, 401, { error: "Unauthorized", requestId });
      return;
    }

    // Atomically consume the request nonce and the signed OIDC token's jti.
    // Reusing a valid token with a fresh client nonce is still a replay.
    let replayResult;
    try {
      const store = await nonceStorePromise;
      replayResult = await store.consumeMany([nonce, tokenJti.replaceAll("-", "")], clock());
    } catch {
      sendJson(response, 503, { error: "Replay protection unavailable", requestId });
      return;
    }
    if (replayResult !== "valid") {
      const status = replayResult === "replay" ? 409 : replayResult === "capacity" ? 429 : 503;
      sendJson(response, status, { error: replayResult === "replay" ? "Request replay rejected" : "Replay protection unavailable", requestId });
      return;
    }

    let body;
    try { body = await readBody(request); }
    catch (error) {
      const status = error instanceof RequestBodyError ? error.status : 400;
      sendJson(response, status, { error: status === 413 ? "Request too large" : "Invalid request body", requestId });
      return;
    }
    let payload;
    try { payload = JSON.parse(body.toString("utf8")); }
    catch {
      sendJson(response, 400, { error: "Invalid JSON", requestId });
      return;
    }
    if (!payload || typeof payload !== "object" || Array.isArray(payload) ||
        Object.keys(payload).length !== 1 || Object.keys(payload)[0] !== "url" ||
        typeof payload.url !== "string" || payload.url.length < 1 || payload.url.length > 2048) {
      sendJson(response, 400, { error: "Invalid request schema", requestId });
      return;
    }
    let source;
    try {
      source = validateSourceUrl(payload.url);
      hostname = source.hostname;
    } catch {
      sendJson(response, 400, { error: "Invalid source URL", requestId });
      return;
    }
    if (active >= concurrencyLimit) {
      sendJson(response, 429, { error: "Egress capacity is busy", requestId });
      return;
    }

    if (request.aborted || response.destroyed) return;
    request.once("aborted", abortForClientDisconnect);
    response.once("close", onResponseClose);
    active++;
    try {
      const result = await fetchPage(source.href, {
        maxBytes: MAX_RESPONSE_BYTES,
        timeoutMs: 12_000,
        maxRedirects: 3,
        signal: upstreamController.signal,
      });
      let finalUrl;
      try { finalUrl = new URL(result?.finalUrl || ""); } catch { throw new Error("Upstream final URL is invalid"); }
      if (!result || !Buffer.isBuffer(result.body) || result.body.length > MAX_RESPONSE_BYTES ||
          !["text/html", "application/xhtml+xml", "text/plain"].includes(result.contentType) ||
          finalUrl.protocol !== "https:" || finalUrl.hostname !== source.hostname ||
          finalUrl.username || finalUrl.password || (finalUrl.port !== "" && finalUrl.port !== "443") ||
          result.statusCode !== 200) {
        throw new Error("Upstream response violated the egress contract");
      }
      if (response.destroyed || response.writableEnded) return;
      try {
        response.writeHead(200, {
          "content-type": result.contentType + "; charset=utf-8",
          "content-length": String(result.body.length),
          "cache-control": "no-store",
          "connection": "close",
          "x-content-type-options": "nosniff",
          "x-jarvis-final-url": finalUrl.href,
          "x-jarvis-http-status": String(result.statusCode),
          "x-jarvis-request-id": requestId,
        });
        response.end(result.body);
      } catch {
        try { response.destroy(); } catch { /* Client already disconnected. */ }
        return;
      }
      console.log(JSON.stringify({ event: "official_page_egress", requestId, hostname, outcome: "ok", bytes: result.body.length, durationMs: Math.max(0, clock() - started) }));
    } catch (error) {
      const timeout = /timed out/i.test(error?.message || "");
      const status = timeout ? 504 : 502;
      sendJson(response, status, { error: timeout ? "Source request timed out" : "Source request failed closed", requestId });
      console.log(JSON.stringify({ event: "official_page_egress", requestId, hostname, outcome: timeout ? "timeout" : "upstream_error", durationMs: Math.max(0, clock() - started) }));
    } finally {
      active--;
      request.removeListener("aborted", abortForClientDisconnect);
      response.removeListener("close", onResponseClose);
    }
  };
  let server;
  if (tlsConfig) {
    server = https.createServer({
      key: tlsConfig.key,
      cert: tlsConfig.cert,
      ca: tlsConfig.ca,
      requestCert: true,
      rejectUnauthorized: true,
      minVersion: "TLSv1.2",
      maxHeaderSize: 16 * 1024,
    }, requestHandler);
    server.on("secureConnection", (socket) => {
      const peer = socket.getPeerCertificate(true);
      if (!socket.authorized || !Buffer.isBuffer(peer?.raw)) {
        socket.destroy();
        return;
      }
      const actualFingerprint = createHash("sha256").update(peer.raw).digest();
      if (!timingSafeEqual(actualFingerprint, tlsConfig.expectedClientFingerprint)) {
        socket.destroy();
      }
    });
  } else {
    server = http.createServer({ maxHeaderSize: 16 * 1024 }, requestHandler);
  }
  // Bound accepted sockets independently of the outbound fetch concurrency.
  // Keep a small allowance for health checks and tunnel retries without
  // permitting an unbounded number of idle/slow loopback connections.
  server.maxConnections = Math.max(concurrencyLimit * 4, 32);
  server.requestTimeout = 5_000;
  server.headersTimeout = 5_000;
  server.keepAliveTimeout = 1_000;
  server.maxRequestsPerSocket = 1;
  server.nonceStoreReady = nonceStorePromise;
  server.on("close", () => { void nonceStorePromise.then((store) => store.close()).catch(() => {}); });
  return server;
}

export function assertSupportedNodeRuntime(version = process.versions.node) {
  const major = Number(String(version).split(".", 1)[0]);
  if (major !== 26) {
    throw new Error("Official-page egress service requires Node.js 26 Active LTS.");
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  assertSupportedNodeRuntime();
  if (!process.env.OFFICIAL_PAGE_EGRESS_NONCE_STORE_FILE) {
    throw new Error("OFFICIAL_PAGE_EGRESS_NONCE_STORE_FILE is required in production");
  }
  const server = createEgressServer({ tlsOptions: loadTlsOptionsFromSystemdCredentials() });
  const port = Number(process.env.PORT || 8787);
  if (process.env.HOST && process.env.HOST !== "127.0.0.1") {
    throw new Error("Official-page egress must bind to loopback only");
  }
  const host = "127.0.0.1";
  await server.nonceStoreReady;
  server.listen(port, host, () => {
    console.log(JSON.stringify({ event: "official_page_egress", outcome: "ready", port }));
  });
  const shutdown = () => server.close(async () => {
    try { const store = await server.nonceStoreReady; await store.close(); } catch { /* Shutdown remains best-effort after a store fault. */ }
    process.exit(0);
  });
  process.on("SIGTERM", shutdown);
  process.on("SIGINT", shutdown);
}
