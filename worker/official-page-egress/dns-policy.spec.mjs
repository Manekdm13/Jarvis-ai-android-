import test from "node:test";
import assert from "node:assert/strict";
import { EventEmitter } from "node:events";
import { Readable } from "node:stream";
import { readFileSync } from "node:fs";
import { createDohResolver } from "./src/doh-resolver.mjs";
import { resolveValidatedAddresses } from "./src/dns-policy.mjs";

const HOST = "docs.example.com";
const CNAME_TARGET = "edge.example.net";
const PUBLIC_A = "93.184.216.34";
const PUBLIC_AAAA = "2606:2800:220:1:248:1893:25c8:1946";

function encodeName(name) {
  const labels = name.split(".");
  const chunks = labels.map((label) => {
    const bytes = Buffer.from(label, "ascii");
    if (bytes.length < 1 || bytes.length > 63) throw new Error("invalid DNS label");
    return Buffer.concat([Buffer.from([bytes.length]), bytes]);
  });
  return Buffer.concat([...chunks, Buffer.from([0])]);
}

function ipv4Bytes(address) {
  return Buffer.from(address.split(".").map((part) => Number(part)));
}

function ipv6Bytes(address) {
  const [leftText, rightText = ""] = address.split("::");
  const left = leftText ? leftText.split(":") : [];
  const right = rightText ? rightText.split(":") : [];
  const missing = address.includes("::") ? 8 - left.length - right.length : 0;
  const groups = address.includes("::") ? [...left, ...Array(missing).fill("0"), ...right] : left;
  if (groups.length !== 8) throw new Error("test IPv6 address must expand to eight groups");
  const out = Buffer.alloc(16);
  groups.forEach((part, index) => out.writeUInt16BE(Number.parseInt(part || "0", 16), index * 2));
  return out;
}

function parseQuery(query) {
  const id = query.readUInt16BE(0);
  let offset = 12;
  const labels = [];
  while (offset < query.length) {
    const size = query[offset++];
    if (size === 0) break;
    if (size > 63 || offset + size > query.length) throw new Error("invalid test query name");
    labels.push(query.subarray(offset, offset + size).toString("ascii").toLowerCase());
    offset += size;
  }
  const qtype = query.readUInt16BE(offset);
  const qclass = query.readUInt16BE(offset + 2);
  return { id, name: labels.join("."), type: qtype, qclass, questionEnd: offset + 4 };
}

function encodeRecord({ name, type, data, rawData, declaredLength }) {
  const owner = encodeName(name);
  const rdata = rawData ?? (type === 1 ? ipv4Bytes(data) : type === 28 ? ipv6Bytes(data) : encodeName(data));
  const header = Buffer.alloc(10);
  header.writeUInt16BE(type, 0);
  header.writeUInt16BE(1, 2);
  header.writeUInt32BE(60, 4);
  header.writeUInt16BE(declaredLength ?? rdata.length, 8);
  return Buffer.concat([owner, header, rdata]);
}

function buildResponse(query, records, { rcode = 0, truncated = false, wrongId = false } = {}) {
  const parsed = parseQuery(query);
  const header = Buffer.alloc(12);
  header.writeUInt16BE(wrongId ? (parsed.id ^ 1) : parsed.id, 0);
  header.writeUInt16BE(0x8180 | rcode | (truncated ? 0x0200 : 0), 2);
  header.writeUInt16BE(1, 4);
  header.writeUInt16BE(records.length, 6);
  header.writeUInt16BE(0, 8);
  header.writeUInt16BE(0, 10);
  return Buffer.concat([header, query.subarray(12, parsed.questionEnd), ...records.map(encodeRecord)]);
}

function answerRecords(type, { cname = false, privateAddress = false } = {}) {
  const owner = cname ? CNAME_TARGET : HOST;
  const records = cname ? [{ name: HOST, type: 5, data: CNAME_TARGET }] : [];
  if (type === 1) records.push({ name: owner, type: 1, data: PUBLIC_A });
  if (type === 28) records.push({ name: owner, type: 28, data: privateAddress ? "::1" : PUBLIC_AAAA });
  return records;
}

function makeRequestImpl(answerFor, { failFirstA = false, hang = false, responseOptions = {} } = {}) {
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
    req.end = (body) => {
      const query = Buffer.from(body || []);
      const question = parseQuery(query);
      calls.push({ url: parsed, options, query, question, pinnedIp, lookupError });
      if (lookupError) return req.emit("error", lookupError);
      if (hang) return;
      if (failFirstA && question.type === 1 && pinnedIp === "1.1.1.1" && !failedA) {
        failedA = true;
        const error = new Error("ECONNREFUSED");
        error.code = "ECONNREFUSED";
        return req.emit("error", error);
      }
      const payload = answerFor(question);
      const responseBytes = buildResponse(query, payload.records || [], { ...responseOptions, ...(payload.responseOptions || {}) });
      const response = Readable.from([responseBytes]);
      response.statusCode = 200;
      response.headers = { "content-type": "application/dns-message" };
      callback(response);
    };
    req.destroy = (error) => { if (error) req.emit("error", error); };
    return req;
  };
  return { requestImpl, calls };
}

test("DoH uses DNS wireformat POST, fixed bootstrap IPs, TLS SNI, and certificate verification", async () => {
  const fake = makeRequestImpl((question) => ({ records: answerRecords(question.type === 1 ? 1 : 28) }));
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.deepEqual(new Set(addresses.map((item) => item.address)), new Set([PUBLIC_A, PUBLIC_AAAA]));
  assert.equal(fake.calls.length, 2);
  for (const call of fake.calls) {
    assert.equal(call.url.origin, "https://cloudflare-dns.com");
    assert.equal(call.url.pathname, "/dns-query");
    assert.equal(call.options.method, "POST");
    assert.ok(Buffer.isBuffer(call.query));
    assert.equal(call.question.name, HOST);
    assert.ok([1, 28].includes(call.question.type));
    assert.equal(call.question.qclass, 1);
    assert.ok(["1.1.1.1", "1.0.0.1"].includes(call.pinnedIp));
    assert.equal(call.options.servername, "cloudflare-dns.com");
    assert.equal(call.options.rejectUnauthorized, true);
    assert.equal(call.options.minVersion, "TLSv1.2");
    assert.equal(call.options.agent, false);
    assert.equal(call.options.headers.Accept, "application/dns-message");
    assert.equal(call.options.headers["Content-Type"], "application/dns-message");
  }
});

test("DoH follows resolver-provided CNAME chains and falls back only to the second fixed bootstrap IP", async () => {
  const fake = makeRequestImpl((question) => ({ records: answerRecords(question.type === 1 ? 1 : 28, { cname: true }) }), { failFirstA: true });
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.equal(addresses.length, 2);
  assert.ok(fake.calls.some((call) => call.question.type === 1 && call.pinnedIp === "1.1.1.1"));
  assert.ok(fake.calls.some((call) => call.question.type === 1 && call.pinnedIp === "1.0.0.1"));
});

test("DoH rejects NXDOMAIN, SERVFAIL, truncation, and mismatched transaction IDs", async (t) => {
  for (const [name, responseOptions] of [
    ["NXDOMAIN", { rcode: 3 }],
    ["SERVFAIL", { rcode: 2 }],
    ["truncated", { truncated: true }],
    ["mismatched transaction ID", { wrongId: true }],
  ]) {
    await t.test(name, async () => {
      const fake = makeRequestImpl(() => ({ records: [] }), { responseOptions });
      const resolver = createDohResolver({ requestImpl: fake.requestImpl });
      await assert.rejects(resolveValidatedAddresses(HOST, resolver), /DoH|DNS|truncated|response|rcode/i);
    });
  }
});

test("DoH rejects malformed resource records and the full resolver rejects mixed public/private RRsets", async (t) => {
  await t.test("malformed A record length", async () => {
    const fake = makeRequestImpl((question) => ({
      records: [{ name: HOST, type: 1, rawData: Buffer.from([1, 2, 3]), declaredLength: 3 }],
    }));
    const resolver = createDohResolver({ requestImpl: fake.requestImpl });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /malformed|length|DNS/i);
  });
  await t.test("private AAAA mixed with public A", async () => {
    const fake = makeRequestImpl((question) => ({ records: answerRecords(question.type === 1 ? 1 : 28, { privateAddress: true }) }));
    const resolver = createDohResolver({ requestImpl: fake.requestImpl });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /unsafe|non-public/i);
  });
});

test("DoH NODATA for one family is accepted only when the other family has public answers", async () => {
  const fake = makeRequestImpl((question) => ({
    records: question.type === 1 ? [] : answerRecords(28),
  }));
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  const addresses = await resolveValidatedAddresses(HOST, resolver);
  assert.deepEqual(addresses.map((item) => item.address), [PUBLIC_AAAA]);
});

test("DoH request timeouts are bounded and resolver cancellation aborts active requests", async (t) => {
  await t.test("timeout", async () => {
    const fake = makeRequestImpl(() => ({ records: [] }), { hang: true });
    const resolver = createDohResolver({ requestImpl: fake.requestImpl, timeoutMs: 100 });
    await assert.rejects(resolveValidatedAddresses(HOST, resolver), /timed out|DoH|DNS/i);
  });
  await t.test("cancel", async () => {
    const fake = makeRequestImpl(() => ({ records: [] }), { hang: true });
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

test("DoH does not retry malformed DNS responses against the second bootstrap IP", async () => {
  const fake = makeRequestImpl(() => ({ records: [] }), { responseOptions: { wrongId: true } });
  const resolver = createDohResolver({ requestImpl: fake.requestImpl });
  await assert.rejects(resolveValidatedAddresses(HOST, resolver), /DoH|DNS|response/i);
  assert.equal(fake.calls.length, 2);
  assert.ok(fake.calls.every((call) => call.pinnedIp === "1.1.1.1"));
});

test("systemd service does not configure plaintext DNS resolver overrides", async () => {
  const service = readFileSync(new URL("./deploy/jarvis-official-page-egress.service", import.meta.url), "utf8");
  assert.doesNotMatch(service, /OFFICIAL_PAGE_EGRESS_DNS_SERVERS|JARVIS_EGRESS_DNS_SERVERS/);
});
