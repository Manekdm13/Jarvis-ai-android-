import test from "node:test";
import assert from "node:assert/strict";
import { createHash, createHmac, randomBytes } from "node:crypto";
import { createEgressServer } from "../official-page-egress/src/server.mjs";

const secret = "0123456789abcdef0123456789abcdef";
function signedHeaders(body, { timestamp = Date.now(), nonce = randomBytes(16).toString("hex"), key = secret } = {}) {
  const bodyHash = createHash("sha256").update(body).digest("hex");
  const canonical = [String(timestamp), nonce, bodyHash].join("\n");
  const signature = createHmac("sha256", key).update(canonical).digest("hex");
  return { "content-type": "application/json", "x-jarvis-timestamp": String(timestamp), "x-jarvis-nonce": nonce, "x-jarvis-body-sha256": bodyHash, "x-jarvis-signature": signature };
}
async function withServer(options, run) {
  const server = createEgressServer({ secret, ...options });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  try { await run("http://127.0.0.1:" + address.port); }
  finally { await new Promise((resolve) => server.close(resolve)); }
}
async function post(base, body, headers = signedHeaders(body)) {
  return fetch(base + "/v1/read", { method: "POST", headers, body });
}

test("accepts a valid signed request and returns only bounded page content", async () => {
  let calls = 0;
  await withServer({ fetchPage: async (url) => { calls++; assert.equal(url, "https://docs.example.com/terms"); return { finalUrl: url, statusCode: 200, contentType: "text/html", body: Buffer.from("<title>Terms</title>") }; } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/terms" });
    const response = await post(base, body);
    assert.equal(response.status, 200);
    assert.equal(response.headers.get("content-type"), "text/html; charset=utf-8");
    assert.equal(response.headers.get("x-jarvis-final-url"), "https://docs.example.com/terms");
    assert.equal(await response.text(), "<title>Terms</title>");
    assert.equal(calls, 1);
  });
});

test("rejects invalid HMAC and altered body before invoking the fetcher", async () => {
  let calls = 0;
  await withServer({ fetchPage: async () => { calls++; throw new Error("must not run"); } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const badSignature = signedHeaders(body);
    badSignature["x-jarvis-signature"] = "0".repeat(64);
    assert.equal((await post(base, body, badSignature)).status, 401);
    const valid = signedHeaders(body);
    assert.equal((await post(base, body + " ", valid)).status, 401);
    assert.equal(calls, 0);
  });
});

test("rejects stale and pre-start signed requests", async () => {
  await withServer({ fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const stale = signedHeaders(body, { timestamp: Date.now() - 60_000 });
    assert.equal((await post(base, body, stale)).status, 401);
  });
});

test("rejects nonce replay", async () => {
  await withServer({ fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }) }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const headers = signedHeaders(body);
    assert.equal((await post(base, body, headers)).status, 200);
    assert.equal((await post(base, body, headers)).status, 409);
  });
});

test("rejects malformed JSON, unknown fields, oversized request bodies and unsupported routes", async () => {
  await withServer({ fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
    const malformed = "{";
    assert.equal((await post(base, malformed)).status, 400);
    const extra = JSON.stringify({ url: "https://docs.example.com/", headers: { cookie: "secret" } });
    assert.equal((await post(base, extra)).status, 400);
    const huge = JSON.stringify({ url: "https://docs.example.com/", padding: "x".repeat(9000) });
    assert.equal((await post(base, huge)).status, 413);
    assert.equal((await fetch(base + "/admin")).status, 404);
    assert.equal((await fetch(base + "/v1/read")).status, 405);
  });
});

test("health endpoint reveals readiness only and does not require request signing", async () => {
  await withServer({ fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
    const response = await fetch(base + "/healthz");
    assert.equal(response.status, 200);
    assert.deepEqual(await response.json(), { status: "ok" });
  });
});

test("enforces concurrency limit and releases capacity after completion", async () => {
  let release;
  const blocked = new Promise((resolve) => { release = resolve; });
  let started = 0;
  await withServer({ concurrencyLimit: 1, fetchPage: async (url) => { started++; await blocked; return { finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }; } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const first = post(base, body);
    await new Promise((resolve) => setTimeout(resolve, 20));
    const second = await post(base, body);
    assert.equal(second.status, 429);
    assert.equal(started, 1);
    release();
    assert.equal((await first).status, 200);
  });
});


test("rejects a valid signature created before this service process started", async () => {
  const fixedNow = 1_800_000_000_000;
  await withServer({ clock: () => fixedNow, fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const oldButWithinClockWindow = signedHeaders(body, { timestamp: fixedNow - 1500 });
    assert.equal((await post(base, body, oldButWithinClockWindow)).status, 401);
  });
});
