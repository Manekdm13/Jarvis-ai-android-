import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";
import { createPairedGatewayHarness } from "./paired_gateway_harness.mjs";

const canonical = value => {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key => JSON.stringify(key) + ":" + canonical(value[key])).join(",") + "}";
};
const rawToDer = raw => {
  const integer = bytes => {
    let start = 0;
    while (start < bytes.length - 1 && bytes[start] === 0) start++;
    let value = Buffer.from(bytes.subarray(start));
    if (value[0] & 0x80) value = Buffer.concat([Buffer.from([0]), value]);
    return Buffer.concat([Buffer.from([0x02, value.length]), value]);
  };
  const body = Buffer.concat([integer(raw.subarray(0, 32)), integer(raw.subarray(32, 64))]);
  return Buffer.concat([Buffer.from([0x30, body.length]), body]);
};
const responseJson = async response => ({ status: response.status, body: await response.json() });

async function fixture() {
  const paired = await createPairedGatewayHarness(worker);
  const ownerKeys = await crypto.subtle.generateKey(
    { name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"],
  );
  const publicJwk = await crypto.subtle.exportKey("jwk", ownerKeys.publicKey);
  const env = paired.env({
    JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK: JSON.stringify({
      kty: "EC", crv: "P-256", x: publicJwk.x, y: publicJwk.y,
      use: "sig", alg: "ES256", kid: "owner-key-ci",
    }),
    JARVIS_OWNER_APPROVAL_OWNER_ID: "jarvis-owner-ci",
    JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID: "owner-key-ci",
  });
  const now = Date.now();
  const envelope = {
    schema_version: 1,
    owner_id: "jarvis-owner-ci",
    signing_key_id: "owner-key-ci",
    approval_id: "owner-approval-route-ci-123",
    tool_name: "math.calculate",
    input: { expression: "2+2" },
    issued_at_ms: now,
    expires_at_ms: now + 60_000,
  };
  const sign = async value => {
    const unsigned = { ...value };
    delete unsigned.signature;
    const raw = new Uint8Array(await crypto.subtle.sign(
      { name: "ECDSA", hash: "SHA-256" },
      ownerKeys.privateKey,
      new TextEncoder().encode(canonical(unsigned)),
    ));
    return { ...unsigned, signature: Buffer.from(rawToDer(raw)).toString("base64url") };
  };
  const send = async (value, bindings = env) => paired.fetch(
    new Request("https://jarvis.example/v1/owner/actions/execute", {
      method: "POST",
      headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.20" },
      body: JSON.stringify(value),
    }),
    bindings,
  );
  return { paired, ownerKeys, env, envelope, sign, send };
}

test("owner action route requires paired-device authentication before owner signature handling", async () => {
  const { env } = await fixture();
  const response = await worker.fetch(new Request("https://jarvis.example/v1/owner/actions/execute", {
    method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
  }), env);
  assert.equal(response.status, 401);
});

test("owner action route fails closed when the pinned owner key configuration is missing", async () => {
  const { envelope, sign, send, env } = await fixture();
  const signed = await sign(envelope);
  delete env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK;
  const result = await responseJson(await send(signed, env));
  assert.equal(result.status, 503);
});

test("owner action route rejects a tampered signature before tool routing", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign(envelope);
  signed.input.expression = "99+1";
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 401);
  assert.match(result.body.error, /signature verification failed/i);
});

test("owner action route rejects owner-signed tools that are not registered as consequential gated tools", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign(envelope);
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 403);
  assert.match(result.body.error, /not registered as an owner-approval-gated/i);
});

test("owner action route rejects unknown tool names even when the envelope is correctly signed", async () => {
  const { envelope, sign, send } = await fixture();
  const signed = await sign({ ...envelope, tool_name: "marketplace.unknown.submit" });
  const result = await responseJson(await send(signed));
  assert.equal(result.status, 403);
});

test("owner action route rejects an envelope signed for a different pinned owner", async () => {
  const { envelope, sign, send, env } = await fixture();
  const signed = await sign(envelope);
  env.JARVIS_OWNER_APPROVAL_OWNER_ID = "other-owner";
  const result = await responseJson(await send(signed, env));
  assert.equal(result.status, 401);
});

test("owner action route rejects oversized request bodies after authenticating the paired device", async () => {
  const { send } = await fixture();
  const result = await responseJson(await send({
    schema_version: 1, owner_id: "jarvis-owner-ci", signing_key_id: "owner-key-ci",
    approval_id: "owner-approval-oversized-123", tool_name: "math.calculate",
    input: { value: "x".repeat(25_000) }, issued_at_ms: Date.now(),
    expires_at_ms: Date.now() + 60_000, signature: "A".repeat(64),
  }));
  assert.equal(result.status, 413);
});
