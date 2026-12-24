import test from "node:test";
import assert from "node:assert/strict";
import { randomBytes } from "node:crypto";
import http from "node:http";
import { chmod, mkdtemp, rm, stat, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { assertSupportedNodeRuntime, createEgressServer } from "../official-page-egress/src/server.mjs";

test("standalone egress service refuses unsupported Node.js runtimes", () => {
  assert.doesNotThrow(() => assertSupportedNodeRuntime("26.0.0"));
  assert.doesNotThrow(() => assertSupportedNodeRuntime("26.4.1"));
  assert.throws(() => assertSupportedNodeRuntime("22.20.0"), /requires Node\.js 26/i);
  assert.throws(() => assertSupportedNodeRuntime("27.0.0"), /requires Node\.js 26/i);
});
let issuedTokenCount = 0;
const tokenJtis = new Map();
function authHeaders({ nonce = randomBytes(16).toString("hex"), token } = {}) {
  if (typeof token !== "string") {
    issuedTokenCount++;
    token = "header.payload-" + issuedTokenCount + ".signature";
    tokenJtis.set(token, "00000000-0000-4000-8000-" + String(issuedTokenCount).padStart(12, "0"));
  }
  return { "content-type": "application/json", authorization: "Bearer " + token, "x-jarvis-request-nonce": nonce };
}
async function withServer(options, run) {
  const server = createEgressServer({
    allowInsecureTestTransport: true,
    verifyWorkerToken: async (token) => {
      const jti = tokenJtis.get(token);
      if (!jti) throw new Error("Invalid Worker token");
      return { sub: "worker:test", execution: "deployed", jti };
    },
    ...options,
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  try { await run("http://127.0.0.1:" + address.port, server); }
  finally { await new Promise((resolve) => server.close(resolve)); }
}
async function post(base, body, headers = authHeaders()) {
  return fetch(base + "/v1/read", { method: "POST", headers, body });
}

test("accepts a valid deployed Worker OIDC request and returns only bounded page content", async () => {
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

test("rejects invalid or missing Worker bearer tokens before invoking the fetcher", async () => {
  let calls = 0;
  await withServer({ fetchPage: async () => { calls++; throw new Error("must not run"); } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    assert.equal((await post(base, body, authHeaders({ token: "invalid.token.value" }))).status, 401);
    const missing = authHeaders();
    delete missing.authorization;
    assert.equal((await post(base, body, missing)).status, 401);
    assert.equal(calls, 0);
  });
});

test("rejects malformed request nonces before invoking the fetcher", async () => {
  await withServer({ fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    assert.equal((await post(base, body, authHeaders({ nonce: "invalid-nonce" }))).status, 401);
  });
});

test("rejects request nonce replay even when a fresh OIDC token is presented", async () => {
  await withServer({ fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }) }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const headers = authHeaders();
    assert.equal((await post(base, body, headers)).status, 200);
    const freshTokenSameNonce = authHeaders({ nonce: headers["x-jarvis-request-nonce"] });
    assert.equal((await post(base, body, freshTokenSameNonce)).status, 409);
  });
});

test("rejects OIDC token jti replay even when the request nonce changes", async () => {
  let calls = 0;
  await withServer({
    fetchPage: async (url) => {
      calls++;
      return { finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") };
    },
  }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const first = authHeaders();
    assert.equal((await post(base, body, first)).status, 200);
    const replayedToken = { ...first, "x-jarvis-request-nonce": randomBytes(16).toString("hex") };
    assert.equal((await post(base, body, replayedToken)).status, 409);
    assert.equal(calls, 1);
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

test("bounds accepted TCP connections independently of outbound fetch concurrency", async () => {
  await withServer({
    concurrencyLimit: 1,
    fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }),
  }, async (_base, server) => {
    assert.equal(server.maxConnections, 32);
    assert.equal(server.requestTimeout, 5_000);
    assert.equal(server.headersTimeout, 5_000);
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


test("nonce replay protection survives service restart with a durable store", async () => {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-nonce-"));
  const nonceStoreFile = join(directory, "nonces.jsonl");
  const body = JSON.stringify({ url: "https://docs.example.com/" });
  const headers = authHeaders();
  try {
    await withServer({ nonceStoreFile, fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }) }, async (base) => {
      assert.equal((await post(base, body, headers)).status, 200);
    });
    await withServer({ nonceStoreFile, fetchPage: async () => { throw new Error("replayed request must not execute"); } }, async (base) => {
      const freshTokenSameNonce = authHeaders({ nonce: headers["x-jarvis-request-nonce"] });
      assert.equal((await post(base, body, freshTokenSameNonce)).status, 409);
    });
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("nonce store initialization preserves permissions on an existing parent directory", async () => {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-parent-mode-"));
  const nonceStoreFile = join(directory, "nonces.jsonl");
  await chmod(directory, 0o755);
  try {
    await withServer({
      nonceStoreFile,
      fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }),
    }, async (_base, server) => {
      await server.nonceStoreReady;
      assert.equal((await stat(directory)).mode & 0o777, 0o755);
    });
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("fails health closed if the durable nonce store is corrupt", async () => {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-corrupt-"));
  const nonceStoreFile = join(directory, "nonces.jsonl");
  await writeFile(nonceStoreFile, "not-json\\n", { mode: 0o600 });
  try {
    await withServer({ nonceStoreFile, fetchPage: async () => { throw new Error("must not run"); } }, async (base) => {
      assert.equal((await fetch(base + "/healthz")).status, 503);
    });
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});


test("rejects private or non-HTTPS source URLs before invoking the fetcher", async () => {
  let calls = 0;
  await withServer({ fetchPage: async () => { calls++; throw new Error("must not run"); } }, async (base) => {
    for (const url of ["http://example.com/", "https://127.0.0.1/", "https://localhost/", "https://docs.example.com:8443/", "https://metadata.arpa/"]) {
      const body = JSON.stringify({ url });
      assert.equal((await post(base, body)).status, 400);
    }
    assert.equal(calls, 0);
  });
});

test("rejects a fetcher response whose final host differs from the requested host", async () => {
  await withServer({ fetchPage: async () => ({ finalUrl: "https://attacker.example.net/", statusCode: 200, contentType: "text/html", body: Buffer.from("no") }) }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    assert.equal((await post(base, body)).status, 502);
  });
});


test("aborts the upstream fetch when the Worker client disconnects", async () => {
  let upstreamSignal;
  let startedResolve;
  const started = new Promise((resolve) => { startedResolve = resolve; });
  await withServer({
    fetchPage: async (_url, options) => {
      upstreamSignal = options.signal;
      startedResolve();
      return new Promise((resolve, reject) => {
        options.signal.addEventListener("abort", () => reject(options.signal.reason), { once: true });
      });
    },
  }, async (base) => {
    const target = new URL(base);
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const request = http.request({
      host: target.hostname,
      port: Number(target.port),
      path: "/v1/read",
      method: "POST",
      headers: authHeaders(),
    });
    request.on("error", () => {});
    request.end(body);
    await started;
    const aborted = new Promise((resolve) => upstreamSignal.addEventListener("abort", resolve, { once: true }));
    request.destroy();
    await aborted;
    assert.equal(upstreamSignal.aborted, true);
  });
});


test("nonce replay remains rejected through the full five-minute OIDC token lifetime", async () => {
  let now = 1_700_000_000_000;
  await withServer({
    clock: () => now,
    fetchPage: async (url) => ({ finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") }),
  }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const headers = authHeaders({ nonce: "a".repeat(32) });
    assert.equal((await post(base, body, headers)).status, 200);
    now += 359_000;
    const freshTokenSameNonce = authHeaders({ nonce: headers["x-jarvis-request-nonce"] });
    assert.equal((await post(base, body, freshTokenSameNonce)).status, 409);
  });
});
