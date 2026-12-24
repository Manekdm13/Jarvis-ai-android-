import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { Readable } from "node:stream";
import { createPinnedLookup, fetchPinnedHttps } from "../official-page-egress/src/pinned-fetch.mjs";
const publicResolver = { resolve4: async () => ["93.184.216.34"], resolve6: async () => { const error = new Error("no AAAA"); error.code = "ENODATA"; throw error; } };
function fakeRequestFactory(responses, captured = []) { return (url, options, callback) => { captured.push({ url: new URL(url), options }); const req = new EventEmitter(); req.end = () => { const next = responses.shift(); if (!next) return req.emit("error", new Error("unexpected request")); const res = Readable.from([Buffer.from(next.body || "")]); res.statusCode = next.statusCode; res.headers = next.headers || { "content-type": "text/html; charset=utf-8" }; callback(res); }; req.destroy = (error) => { if (error) req.emit("error", error); }; return req; }; }
test("pinned lookup returns only the validated IP and rejects hostname substitution", async () => { const lookup = createPinnedLookup("docs.example.com", { address: "93.184.216.34", family: 4 }); const result = await new Promise((resolve, reject) => lookup("docs.example.com", {}, (error, address, family) => error ? reject(error) : resolve({ address, family }))); assert.deepEqual(result, { address: "93.184.216.34", family: 4 }); await assert.rejects(new Promise((resolve, reject) => lookup("attacker.example", {}, (error, address, family) => error ? reject(error) : resolve({ address, family }))), /hostname mismatch/i); });
test("pinned lookup supports Node's all-address callback without resolving again", async () => { const lookup = createPinnedLookup("docs.example.com", { address: "2001:4860:4860::8888", family: 6 }); const result = await new Promise((resolve, reject) => lookup("docs.example.com", { all: true }, (error, addresses) => error ? reject(error) : resolve(addresses))); assert.deepEqual(result, [{ address: "2001:4860:4860::8888", family: 6 }]); });
test("HTTPS transport pins DNS result and preserves SNI and certificate verification", async () => { const captured = []; const result = await fetchPinnedHttps("https://docs.example.com/terms", { resolver: publicResolver, requestImpl: fakeRequestFactory([{ statusCode: 200, body: "<html>ok</html>" }], captured) }); assert.equal(result.statusCode, 200); assert.equal(result.body.toString(), "<html>ok</html>"); assert.equal(captured[0].options.servername, "docs.example.com"); assert.equal(captured[0].options.rejectUnauthorized, true); assert.equal(captured[0].options.minVersion, "TLSv1.2"); assert.equal(captured[0].options.agent, false); const pinned = await new Promise((resolve, reject) => captured[0].options.lookup("docs.example.com", {}, (error, address) => error ? reject(error) : resolve(address))); assert.equal(pinned, "93.184.216.34"); });
test("same-host redirects are re-resolved and re-pinned on every hop", async () => { let dnsCalls = 0; const resolver = { resolve4: async () => { dnsCalls++; return [dnsCalls === 1 ? "93.184.216.34" : "1.1.1.1"]; }, resolve6: async () => { const error = new Error(); error.code = "ENODATA"; throw error; } }; const captured = []; const result = await fetchPinnedHttps("https://docs.example.com/start", { resolver, requestImpl: fakeRequestFactory([{ statusCode: 302, headers: { location: "/final", "content-type": "text/html" } }, { statusCode: 200, body: "done" }], captured) }); assert.equal(result.finalUrl, "https://docs.example.com/final"); assert.equal(dnsCalls, 2); assert.equal(captured.length, 2); assert.equal(await new Promise((resolve, reject) => captured[1].options.lookup("docs.example.com", {}, (e, a) => e ? reject(e) : resolve(a))), "1.1.1.1"); });
test("cross-host, private-address and excessive redirects are rejected before another connection", async () => { const captured = []; await assert.rejects(fetchPinnedHttps("https://docs.example.com/start", { resolver: publicResolver, requestImpl: fakeRequestFactory([{ statusCode: 302, headers: { location: "https://evil.example/steal" } }], captured) }), /cross-host redirect/i); assert.equal(captured.length, 1); await assert.rejects(fetchPinnedHttps("https://docs.example.com/start", { resolver: publicResolver, requestImpl: fakeRequestFactory([{ statusCode: 302, headers: { location: "https://127.0.0.1/admin" } }], []) }), /public HTTPS|IP literal|cross-host redirect/i); });
test("response size and content type are bounded", async () => { await assert.rejects(fetchPinnedHttps("https://docs.example.com/large", { resolver: publicResolver, maxBytes: 4, requestImpl: fakeRequestFactory([{ statusCode: 200, headers: { "content-type": "text/html", "content-length": "5" }, body: "12345" }]) }), /response exceeds/i); await assert.rejects(fetchPinnedHttps("https://docs.example.com/image", { resolver: publicResolver, requestImpl: fakeRequestFactory([{ statusCode: 200, headers: { "content-type": "image/png" }, body: "x" }]) }), /unsupported content type/i); });
test("non-HTTPS, credentials, IP literals and non-default ports are rejected", async () => { for (const url of ["http://docs.example.com/", "https://user:pass@docs.example.com/", "https://127.0.0.1/", "https://docs.example.com:8443/"]) await assert.rejects(fetchPinnedHttps(url, { resolver: publicResolver, requestImpl: fakeRequestFactory([]) })); });
test("redirect loops stop at the configured maximum", async () => { const responses = Array.from({ length: 4 }, () => ({ statusCode: 302, headers: { location: "/again" } })); await assert.rejects(fetchPinnedHttps("https://docs.example.com/start", { resolver: publicResolver, requestImpl: fakeRequestFactory(responses) }), /redirect limit/i); });
test("DNS resolution is covered by the overall timeout", async () => { const resolver = { resolve4: () => new Promise(() => {}), resolve6: () => new Promise(() => {}) }; await assert.rejects(fetchPinnedHttps("https://docs.example.com/start", { resolver, timeoutMs: 100, requestImpl: fakeRequestFactory([]) }), /DNS resolution timed out/i); });


test("connection failure retries only another address from the validated RRset", async () => {
  let attempts = 0;
  const resolver = {
    resolve4: async () => ["93.184.216.34", "1.1.1.1"],
    resolve6: async () => { const error = new Error(); error.code = "ENODATA"; throw error; },
  };
  const requestImpl = (url, options, callback) => {
    attempts++;
    const req = new EventEmitter();
    req.end = () => {
      if (attempts === 1) return req.emit("error", new Error("ECONNREFUSED"));
      const res = Readable.from([Buffer.from("ok")]);
      res.statusCode = 200;
      res.headers = { "content-type": "text/plain" };
      callback(res);
    };
    req.destroy = (error) => { if (error) req.emit("error", error); };
    return req;
  };
  const result = await fetchPinnedHttps("https://docs.example.com/", { resolver, requestImpl });
  assert.equal(result.body.toString(), "ok");
  assert.equal(attempts, 2);
});

test("aborting during DNS resolution cancels the request-owned resolver promptly", async () => {
  const controller = new AbortController();
  let cancelled = false;
  const resolver = {
    resolve4: () => new Promise(() => {}),
    resolve6: () => new Promise(() => {}),
    cancel: () => { cancelled = true; },
  };
  const pending = fetchPinnedHttps("https://docs.example.com/", {
    resolverFactory: () => resolver,
    signal: controller.signal,
    timeoutMs: 2000,
    requestImpl: fakeRequestFactory([]),
  });
  setTimeout(() => controller.abort(), 20);
  await assert.rejects(pending, /aborted during DNS/i);
  assert.equal(cancelled, true);
});


test("DNS rebinding to a private address on a later redirect hop is rejected before a second connection", async () => {
  let lookups = 0;
  const resolver = {
    resolve4: async () => { lookups++; return [lookups === 1 ? "93.184.216.34" : "127.0.0.1"]; },
    resolve6: async () => { const error = new Error(); error.code = "ENODATA"; throw error; },
  };
  const captured = [];
  await assert.rejects(fetchPinnedHttps("https://docs.example.com/start", {
    resolver,
    requestImpl: fakeRequestFactory([{ statusCode: 302, headers: { location: "/again" } }], captured),
  }), /unsafe|non-public/i);
  assert.equal(lookups, 2);
  assert.equal(captured.length, 1);
});


test("does not retry another DNS address after an HTTP response violates content policy", async () => {
  let attempts = 0;
  const resolver = {
    resolve4: async () => ["93.184.216.34", "1.1.1.1"],
    resolve6: async () => { const error = new Error(); error.code = "ENODATA"; throw error; },
  };
  const requestImpl = (url, options, callback) => {
    attempts++;
    const req = new EventEmitter();
    req.end = () => {
      const res = Readable.from([Buffer.from("image")]);
      res.statusCode = 200;
      res.headers = { "content-type": "image/png" };
      callback(res);
    };
    req.destroy = (error) => { if (error) req.emit("error", error); };
    return req;
  };
  await assert.rejects(fetchPinnedHttps("https://docs.example.com/", { resolver, requestImpl }), /unsupported content type/i);
  assert.equal(attempts, 1);
});


test("rejects reserved internal naming suffixes before DNS resolution", async () => {
  const resolver = { resolve4: async () => { throw new Error("DNS must not run"); }, resolve6: async () => { throw new Error("DNS must not run"); } };
  await assert.rejects(fetchPinnedHttps("https://metadata.arpa/", { resolver }), /public HTTPS hostnames/i);
});


test("JSON media types require an explicit internal allowlist", async () => {
  const jsonResponse = { statusCode: 200, headers: { "content-type": "application/json" }, body: "{}" };
  const result = await fetchPinnedHttps("https://oidc.cloudflare.com/accounts/0123456789abcdef0123456789abcdef/.well-known/jwks.json", {
    resolver: publicResolver,
    allowedMediaTypes: ["application/json"],
    accept: "application/json",
    requestImpl: fakeRequestFactory([jsonResponse]),
  });
  assert.equal(result.contentType, "application/json");
  await assert.rejects(fetchPinnedHttps("https://oidc.cloudflare.com/accounts/0123456789abcdef0123456789abcdef/.well-known/jwks.json", {
    resolver: publicResolver,
    requestImpl: fakeRequestFactory([jsonResponse]),
  }), /unsupported content type/i);
});
