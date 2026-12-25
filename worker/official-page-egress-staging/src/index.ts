type TestCase = {
  url: string;
  expectedStatus: 200 | 400 | 401;
  mode?: "tampered-oidc-signature";
};
interface OidcTokenBinding { getToken(): Promise<string>; }
interface PrivateEgressBinding { fetch(input: RequestInfo | URL, init?: RequestInit): Promise<Response>; }
interface Env {
  STAGING_QUALIFY_BEARER?: string;
  EGRESS_OIDC?: OidcTokenBinding;
  PRIVATE_EGRESS?: PrivateEgressBinding;
}
const ROUTE = "/qualify/read";
const PRIVATE_API = "https://localhost/v1/read";
const MAX_REQUEST_BYTES = 1024;
const MAX_RESPONSE_BYTES = 1024 * 1024;
const SAMPLE_BYTES = 256;
const TEST_CASES: Record<string, TestCase> = Object.freeze({
  "public-html": { url: "https://developers.cloudflare.com/workers-vpc/", expectedStatus: 200 },
  "private-ipv4": { url: "https://127.0.0.1/", expectedStatus: 400 },
  "private-hostname": { url: "https://localhost/", expectedStatus: 400 },
  "plaintext-http": { url: "http://example.com/", expectedStatus: 400 },
  "nonstandard-port": { url: "https://example.com:8443/", expectedStatus: 400 },
  "private-ipv6-loopback": { url: "https://[::1]/", expectedStatus: 400 },
  "private-ipv6-linklocal": { url: "https://[fe80::1]/", expectedStatus: 400 },
  "private-ipv6-ula": { url: "https://[fc00::1]/", expectedStatus: 400 },
  "documentation-ipv6": { url: "https://[2001:db8::1]/", expectedStatus: 400 },
  "ipv4-mapped-ipv6": { url: "https://[::ffff:127.0.0.1]/", expectedStatus: 400 },
  "shared-ipv4": { url: "https://100.64.0.1/", expectedStatus: 400 },
  "documentation-ipv4": { url: "https://192.0.2.1/", expectedStatus: 400 },
  "multicast-ipv4": { url: "https://224.0.0.1/", expectedStatus: 400 },
  "limited-broadcast-ipv4": { url: "https://255.255.255.255/", expectedStatus: 400 },
  "reserved-hostname": { url: "https://service.internal/", expectedStatus: 400 },
  "invalid-oidc-signature": {
    url: "https://developers.cloudflare.com/workers-vpc/",
    expectedStatus: 401,
    mode: "tampered-oidc-signature",
  },
});
function json(body: Record<string, unknown>, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: {
    "content-type": "application/json; charset=utf-8",
    "cache-control": "no-store",
    "x-content-type-options": "nosniff",
  }});
}
function constantTimeEqual(left: string, right: string): boolean {
  const maxLength = Math.max(left.length, right.length);
  let difference = left.length ^ right.length;
  for (let index = 0; index < maxLength; index++) {
    difference |= (left.charCodeAt(index) || 0) ^ (right.charCodeAt(index) || 0);
  }
  return difference === 0;
}
async function readBounded(stream: ReadableStream<Uint8Array> | null, limit: number): Promise<Uint8Array> {
  if (!stream) return new Uint8Array();
  const reader = stream.getReader();
  const chunks: Uint8Array[] = [];
  let total = 0;
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      total += value.byteLength;
      if (total > limit) {
        await reader.cancel("qualification body exceeded its byte limit");
        throw new Error("Body exceeds the qualification byte limit");
      }
      chunks.push(value);
    }
  } catch (error) {
    try { await reader.cancel(); } catch { /* Best-effort stream cancellation. */ }
    throw error;
  }
  const result = new Uint8Array(total);
  let offset = 0;
  for (const chunk of chunks) { result.set(chunk, offset); offset += chunk.byteLength; }
  return result;
}
function tamperOidcSignature(token: string): string {
  const parts = token.split(".");
  if (parts.length !== 3 || parts[2].length < 1) {
    throw new Error("Cloudflare OIDC binding returned a malformed JWT");
  }
  const first = parts[2][0] === "A" ? "B" : "A";
  return parts[0] + "." + parts[1] + "." + first + parts[2].slice(1);
}
function makeNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}
function isExpectedPublicResult(testCase: TestCase, finalUrlHeader: string | null, contentType: string): boolean {
  if (testCase.expectedStatus !== 200 || !finalUrlHeader) return false;
  try {
    const expected = new URL(testCase.url);
    const finalUrl = new URL(finalUrlHeader);
    return finalUrl.protocol === "https:" && finalUrl.hostname === expected.hostname &&
      finalUrl.port === "" && !finalUrl.username && !finalUrl.password &&
      ["text/html", "application/xhtml+xml", "text/plain"].includes(contentType);
  } catch { return false; }
}
export default {
  async fetch(request: Request, env: Env): Promise<Response> {
    let requestUrl: URL;
    try { requestUrl = new URL(request.url); }
    catch { return json({ error: "Not found" }, 404); }
    if (requestUrl.pathname !== ROUTE || requestUrl.search !== "" || requestUrl.hash !== "") {
      return json({ error: "Not found" }, 404);
    }
    if (request.method !== "POST") return json({ error: "Method not allowed" }, 405);
    const configuredSecret = env.STAGING_QUALIFY_BEARER;
    if (typeof configuredSecret !== "string" || configuredSecret.length < 32 || configuredSecret.length > 256) {
      return json({ error: "Qualification route is not configured" }, 503);
    }
    const authorization = request.headers.get("authorization") || "";
    if (authorization.length > 263 || !authorization.startsWith("Bearer ") ||
        !constantTimeEqual(authorization.slice(7), configuredSecret)) {
      return json({ error: "Unauthorized" }, 401);
    }
    if (request.headers.get("content-type")?.split(";", 1)[0].trim().toLowerCase() !== "application/json") {
      return json({ error: "Unsupported media type" }, 415);
    }
    const contentLength = request.headers.get("content-length");
    if (contentLength !== null && (!/^\d+$/.test(contentLength) || Number(contentLength) > MAX_REQUEST_BYTES)) {
      return json({ error: "Request body too large" }, 413);
    }
    let payload: unknown;
    try {
      const bytes = await readBounded(request.body, MAX_REQUEST_BYTES);
      payload = JSON.parse(new TextDecoder().decode(bytes));
    } catch { return json({ error: "Invalid or oversized JSON body" }, 400); }
    if (!payload || typeof payload !== "object" || Array.isArray(payload)) {
      return json({ error: "Invalid qualification request" }, 400);
    }
    const keys = Object.keys(payload);
    const caseName = (payload as { case?: unknown }).case;
    if (keys.length !== 1 || keys[0] !== "case" ||
        typeof caseName !== "string" || !Object.hasOwn(TEST_CASES, caseName)) {
      return json({ error: "Unknown qualification case" }, 400);
    }
    if (!env.EGRESS_OIDC || !env.PRIVATE_EGRESS) {
      return json({ error: "Private qualification bindings are unavailable" }, 503);
    }
    const testCase = TEST_CASES[caseName];
    try {
      const token = await env.EGRESS_OIDC.getToken();
      if (typeof token !== "string" || token.length < 32 || token.length > 8192) {
        return json({ error: "OIDC token binding returned an invalid token" }, 502);
      }
      const requestToken = testCase.mode === "tampered-oidc-signature"
        ? tamperOidcSignature(token)
        : token;
      const upstream = await env.PRIVATE_EGRESS.fetch(PRIVATE_API, {
        method: "POST",
        headers: {
          "authorization": "Bearer " + requestToken,
          "content-type": "application/json",
          "x-jarvis-request-nonce": makeNonce(),
        },
        body: JSON.stringify({ url: testCase.url }),
        redirect: "manual",
        signal: request.signal,
      });
      const body = await readBounded(upstream.body, MAX_RESPONSE_BYTES);
      const contentType = (upstream.headers.get("content-type") || "").split(";", 1)[0].trim().toLowerCase();
      const finalUrl = upstream.headers.get("x-jarvis-final-url");
      const passed = upstream.status === testCase.expectedStatus &&
        (testCase.expectedStatus === 400 || isExpectedPublicResult(testCase, finalUrl, contentType));
      return json({
        passed,
        testCase: caseName,
        expectedStatus: testCase.expectedStatus,
        upstreamStatus: upstream.status,
        finalUrl: finalUrl && testCase.expectedStatus === 200 ? finalUrl : null,
        contentType,
        bytes: body.byteLength,
        sample: new TextDecoder().decode(body.subarray(0, SAMPLE_BYTES)),
      }, passed ? 200 : 502);
    } catch {
      return json({ error: "Private qualification service unavailable", passed: false }, 502);
    }
  },
};
