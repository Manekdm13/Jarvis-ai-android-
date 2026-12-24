import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { Readable } from "node:stream";
import { readFileSync } from "node:fs";
import { createDohResolver } from "./src/doh-resolver.mjs";
import { resolveValidatedAddresses } from "./src/dns-policy.mjs";

const HOST = "docs.example.com";
const PUBLIC_A = "93.184.216.34";
const PUBLIC_AAAA = "2606:2800:220:1:248:1893:25c8:1946";

function makeRequestImpl(answerFor, { failFirstA = false, hang = false } = {}) {
  const calls = [];
  let failedA = false;
  const requestImpl = (url, options, callback) => {
    const parsed = new URL(url);
    let pinnedIp = null;
    let lookupError = null;
    options.lookup(parsed.hostname, {}, (error, address) => {
      lookupError = error || null;
      pinnedIp = address || null;
    });
    const req = new EventEmitter();
    req.end = () => {
      const type = parsed.searchParams.get("type");
      calls.push({ url: parsed, type, pinnedIp, options, lookupError });
      if (lookupError) return req.emit("error", lookupError);
      if (hang) return;
      if (failFirstA && type === "A" && pinnedIp === "1.1.1.1" && !failedA) {
        failedA = true;
        const error = new Error("ECONNREFUSED");
        error.code = "ECONNREFUSED";
        return req.emit("error", error);
      }
      const payload = answerFor(type);
      const response = Readable.from([Buffer.from(JSON.stringify(payload))]);
      response.statusCode = 200;
      response.headers = { "content-type": "application/dns-json" };
      callback(response);
    };
    req.destroy = (error) => { if (error) req.emit("error", error); };
    return req;
  };
  return { requestImpl, calls };
}

function successfulAnswer(type, overrides = {}) {
  const record = type === "A"
    ? { name: HOST + ".", type: 1, TTL: 60, data: PUBLIC_A }
    : { name: HOST + ".", type: 28, TTL: 60, data: PUBLIC_AAAA };
  return { Status: 0, TC: false, Answer: [record], ...overrides };
}

test("DoH queries pin both bootstrap IPs, TLS SNI, and certificate verification", async () => {
  const fake = makeRequestImpl((type) => successfulAnswer(type));
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.deepEqual(new Set(addresses.map((item) => item.address)), new Set([PUBLIC_A, PUBLIC_AAAA]));
  assert.equal(fake.calls.length, 2);
  for (const call of fake.calls) {
    assert.equal(call.url.origin, "https://cloudflare-dns.com");
    assert.equal(call.url.pathname, "/dns-query");
    assert.equal(call.url.searchParams.get("name"), HOST);
    assert.ok(["A", "AAAA"].includes(call.type));
    assert.ok(["1.1.1.1", "1.0.0.1"].includes(call.pinnedIp));
    assert.equal(call.options.servername, "cloudflare-dns.com");
    assert.equal(call.options.rejectUnauthorized, true);
    assert.equal(call.options.minVersion, "TLSv1.2");
    assert.equal(call.options.agent, false);
    assert.equal(call.options.headers.Accept, "application/dns-json");
  }
});

test("DoH falls back only to the second fixed bootstrap IP after connection failure", async () => {
  const fake = makeRequestImpl((type) => successfulAnswer(type), { failFirstA: true });
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.equal(addresses.length, 2);
  assert.ok(fake.calls.some((call) => call.type === "A" && call.pinnedIp === "1.1.1.1"));
  assert.ok(fake.calls.some((call) => call.type === "A" && call.pinnedIp === "1.0.0.1"));
});

test("DoH rejects NXDOMAIN, SERVFAIL, and truncated responses", async (t) => {
  for (const [name, payload] of [
    ["NXDOMAIN", { Status: 3, TC: false, Answer: [] }],
    ["SERVFAIL", { Status: 2, TC: false, Answer: [] }],
    ["truncated", { Status: 0, TC: true, Answer: [] }],
  ]) {
    await t.test(name, async () => {
      const fake = makeRequestImpl(() => payload);
      const resolver = createDohResolver({ requestImpl: fake.requestImpl });
      await assert.rejects(resolveValidatedAddresses(HOST, resolver), /DoH|DNS|truncated|status/i);
    });
  }
});

test("DoH rejects malformed records and the complete resolver rejects mixed public/private RRsets", async (t) => {
  await t.test("malformed address data", async () => {
    const fake = makeRequestImpl((type) => successfulAnswer(type, {
      Answer: [{ name: HOST + ".", type: 1, TTL: 60, data: "not-an-ip" }],
    }));
    const resolver = createDohResolver({ requestImpl: fake.requestImpl });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /malformed|unsafe|address/i);
  });
  await t.test("private AAAA mixed with public A", async () => {
    const fake = makeRequestImpl((type) => successfulAnswer(type, {
      Answer: [type === "A"
        ? { name: HOST + ".", type: 1, TTL: 60, data: PUBLIC_A }
        : { name: HOST + ".", type: 28, TTL: 60, data: "::1" }],
    }));
    const resolver = createDohResolver({ requestImpl: fake.requestImpl });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /unsafe|non-public/i);
  });
});

test("DoH NODATA for one family is accepted only when the other family has public answers", async () => {
  const fake = makeRequestImpl((type) => type === "A"
    ? { Status: 0, TC: false, Answer: [] }
    : successfulAnswer("AAAA"));
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.deepEqual(addresses.map((item) => item.address), [PUBLIC_AAAA]);
});

test("DoH request timeouts are bounded and resolver cancellation aborts active requests", async (t) => {
  await t.test("timeout", async () => {
    const fake = makeRequestImpl(() => successfulAnswer("A"), { hang: true });
    const resolver = createDohResolver({ requestImpl: fake.requestImpl, timeoutMs: 100 });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /timed out|DoH|DNS/i);
  });
  await t.test("cancel", async () => {
    const fake = makeRequestImpl(() => successfulAnswer("A"), { hang: true });
    const resolver = createDohResolver({ requestImpl: fake.requestImpl, timeoutMs: 2_000 });
    const pending = resolveValidatedAddresses(HOST, resolver);
    setTimeout(() => resolver.cancel(), 20);
    await assert.rejects(pending, /cancel|aborted|DoH|DNS/i);
  });
});

test("DNS policy no longer imports the operating-system DNS resolver", () => {
  const source = readFileSync(new URL("./src/dns-policy.mjs", import.meta.url), "utf8");
  assert.doesNotMatch(source, /node:dns|dns\.promises\.Resolver|setServers/);
});
