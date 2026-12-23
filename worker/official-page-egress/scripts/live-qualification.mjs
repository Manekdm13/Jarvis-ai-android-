#!/usr/bin/env node
import { createHash, createHmac, randomBytes } from "node:crypto";
import { isIP } from "node:net";

const required = [
  "OFFICIAL_PAGE_EGRESS_URL",
  "OFFICIAL_PAGE_EGRESS_ALLOWED_HOST",
  "OFFICIAL_PAGE_EGRESS_HMAC_SECRET",
  "OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID",
  "OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET",
  "EGRESS_TEST_PUBLIC_URL",
  "EGRESS_TEST_MIXED_DNS_URL",
  "EGRESS_TEST_CROSS_HOST_REDIRECT_URL",
  "EGRESS_TEST_REBIND_URL",
];
for (const key of required) {
  if (!process.env[key]) {
    process.stderr.write("Missing required qualification setting: " + key + "\n");
    process.exit(2);
  }
}
const endpoint = new URL(process.env.OFFICIAL_PAGE_EGRESS_URL);
const allowedHost = process.env.OFFICIAL_PAGE_EGRESS_ALLOWED_HOST.trim().toLowerCase();
let canonicalAllowedHost;
try {
  canonicalAllowedHost = new URL("https://" + allowedHost).hostname;
} catch {
  throw new Error("OFFICIAL_PAGE_EGRESS_ALLOWED_HOST must be a canonical public DNS hostname");
}
const allowedHostLabels = allowedHost.split(".");
const reservedHostSuffixes = [
  "localhost", "local", "localdomain", "internal", "intranet", "test",
  "invalid", "example", "onion", "home.arpa", "arpa", "alt", "corp",
  "lan", "home", "private",
];
if (!allowedHost || canonicalAllowedHost !== allowedHost || isIP(allowedHost) !== 0 ||
    !allowedHost.includes(".") || allowedHost.endsWith(".") ||
    allowedHostLabels.some((label) => label.length < 1 || label.length > 63 ||
      !/^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?$/.test(label)) ||
    reservedHostSuffixes.some((suffix) => allowedHost === suffix || allowedHost.endsWith("." + suffix)) ||
    endpoint.hostname.toLowerCase() !== allowedHost ||
    endpoint.protocol !== "https:" || endpoint.pathname !== "/v1/read" ||
    endpoint.username || endpoint.password || endpoint.port || endpoint.search || endpoint.hash) {
  throw new Error("OFFICIAL_PAGE_EGRESS_URL must be an HTTPS /v1/read URL on a canonical public OFFICIAL_PAGE_EGRESS_ALLOWED_HOST");
}
const secret = process.env.OFFICIAL_PAGE_EGRESS_HMAC_SECRET;
if (Buffer.byteLength(secret, "utf8") < 32) throw new Error("HMAC secret must be at least 32 bytes");

function accessHeaders() {
  return {
    "CF-Access-Client-Id": process.env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_ID,
    "CF-Access-Client-Secret": process.env.OFFICIAL_PAGE_EGRESS_ACCESS_CLIENT_SECRET,
  };
}
async function call(url) {
  const body = JSON.stringify({ url });
  const timestamp = String(Date.now());
  const nonce = randomBytes(16).toString("hex");
  const bodyHash = createHash("sha256").update(body).digest("hex");
  const canonical = [timestamp, nonce, bodyHash].join("\n");
  const signature = createHmac("sha256", secret).update(canonical).digest("hex");
  return fetch(endpoint.href, {
    method: "POST",
    redirect: "error",
    signal: AbortSignal.timeout(20_000),
    headers: {
      ...accessHeaders(),
      "content-type": "application/json",
      "x-jarvis-timestamp": timestamp,
      "x-jarvis-nonce": nonce,
      "x-jarvis-body-sha256": bodyHash,
      "x-jarvis-signature": signature,
    },
    body,
  });
}
async function healthCheck() {
  const response = await fetch(new URL("/healthz", endpoint).href, {
    headers: accessHeaders(),
    redirect: "error",
    signal: AbortSignal.timeout(10_000),
  });
  if (!response.ok) throw new Error("Private health check failed with status " + response.status);
  const health = await response.json();
  if (health?.status !== "ok") throw new Error("Private health check returned an invalid readiness response");
  process.stdout.write("PASS private tunnel and service health\n");
}
async function expectSuccess(name, url) {
  const response = await call(url);
  if (response.status !== 200) throw new Error(name + " expected HTTP 200, received " + response.status);
  const finalUrl = response.headers.get("x-jarvis-final-url");
  const expectedHost = new URL(url).hostname;
  if (!finalUrl || new URL(finalUrl).hostname !== expectedHost) throw new Error(name + " returned an unexpected final host");
  const length = Number(response.headers.get("content-length") || 0);
  if (length > 1024 * 1024) throw new Error(name + " exceeded the response byte limit");
  await response.arrayBuffer();
  process.stdout.write("PASS " + name + "\n");
}
async function expectRejected(name, url, allowedStatuses) {
  const response = await call(url);
  if (!allowedStatuses.includes(response.status)) {
    throw new Error(name + " expected a fail-closed status " + allowedStatuses.join("/") + ", received " + response.status);
  }
  await response.arrayBuffer();
  process.stdout.write("PASS " + name + " blocked (" + response.status + ")\n");
}

await healthCheck();
await expectSuccess("public HTTPS source", process.env.EGRESS_TEST_PUBLIC_URL);
await expectRejected("private IPv4 literal", "https://127.0.0.1/", [400]);
await expectRejected("plain HTTP source", "http://example.com/", [400]);
await expectRejected("mixed public/private DNS RRset", process.env.EGRESS_TEST_MIXED_DNS_URL, [502, 504]);
await expectRejected("cross-host redirect", process.env.EGRESS_TEST_CROSS_HOST_REDIRECT_URL, [502, 504]);
await expectSuccess("DNS rebinding pinning fixture", process.env.EGRESS_TEST_REBIND_URL);
process.stdout.write("LIVE QUALIFICATION PASSED. Keep the Worker reader flag disabled until firewall and Access configuration are independently inspected.\n");
