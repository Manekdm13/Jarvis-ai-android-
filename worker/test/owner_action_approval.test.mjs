import test from "node:test";
import assert from "node:assert/strict";
import { verifyOwnerActionApprovalEnvelope } from "../src/owner_action_approval.ts";

const verifyForPairedDevice = (env, envelope, now) =>
  verifyOwnerActionApprovalEnvelope(env, envelope, "android-ci-device", now);

const b64url = bytes => Buffer.from(bytes).toString("base64url");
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
  const r = integer(raw.subarray(0, 32));
  const s = integer(raw.subarray(32, 64));
  const body = Buffer.concat([r, s]);
  return Buffer.concat([Buffer.from([0x30, body.length]), body]);
};

async function fixture(now = Date.now()) {
  const pair = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const jwk = await crypto.subtle.exportKey("jwk", pair.publicKey);
  const env = {
    JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK: JSON.stringify({
      kty: "EC", crv: "P-256", x: jwk.x, y: jwk.y,
      kid: "jarvis-owner-p256-test-key", alg: "ES256", use: "sig", ext: true,
    }),
    JARVIS_OWNER_APPROVAL_OWNER_ID: "jarvis-owner-primary",
    JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID: "jarvis-owner-p256-test-key",
  };
  const envelope = {
    schema_version: 2,
    owner_id: env.JARVIS_OWNER_APPROVAL_OWNER_ID,
    device_id: "android-ci-device",
    signing_key_id: env.JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID,
    approval_id: "owner-approval-test-123456",
    tool_name: "marketplace.upwork.proposal.submit",
    input: { proposal: "exact reviewed text", price_minor: 2500, attachments: ["portfolio.pdf"] },
    issued_at_ms: now,
    expires_at_ms: now + 60_000,
  };
  const raw = new Uint8Array(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pair.privateKey, new TextEncoder().encode(canonical(envelope)),
  ));
  envelope.signature = b64url(rawToDer(raw));
  return { env, envelope, now };
}

test("accepts a valid pinned-owner ES256 exact-tool approval and returns trusted registry context", async () => {
  const { env, envelope, now } = await fixture();
  const verified = await verifyForPairedDevice(env, envelope, now);
  assert.deepEqual(verified, {
    approvalId: envelope.approval_id,
    toolName: envelope.tool_name,
    inputCanonical: canonical(envelope.input),
    expiresAt: envelope.expires_at_ms,
  });
});

test("rejects legacy schema-v1 approvals that do not declare the paired-device-bound protocol", async () => {
  const { env, envelope, now } = await fixture();
  await assert.rejects(
    verifyForPairedDevice(env, { ...envelope, schema_version: 1 }, now),
    /schema or pinned identity/i,
  );
});

test("rejects a correctly signed approval presented by a different paired device", async () => {
  const { env, envelope, now } = await fixture();
  await assert.rejects(
    verifyOwnerActionApprovalEnvelope(env, envelope, "different-android-device", now),
    /different paired device/i,
  );
});

test("rejects an approval whose tool name is changed after signing", async () => {
  const { env, envelope, now } = await fixture();
  envelope.tool_name = "marketplace.upwork.profile.update";
  await assert.rejects(verifyForPairedDevice(env, envelope, now));
});

test("rejects an approval whose exact input is changed after signing", async () => {
  const { env, envelope, now } = await fixture();
  envelope.input.proposal = "attacker substituted text";
  await assert.rejects(verifyForPairedDevice(env, envelope, now));
});

test("rejects a signature from a different pinned owner or key identity", async () => {
  const { env, envelope, now } = await fixture();
  env.JARVIS_OWNER_APPROVAL_OWNER_ID = "different-owner";
  await assert.rejects(verifyForPairedDevice(env, envelope, now));
  const second = await fixture(now);
  second.env.JARVIS_OWNER_APPROVAL_SIGNING_KEY_ID = "different-key";
  await assert.rejects(verifyForPairedDevice(second.env, second.envelope, now));
});

test("rejects expired, future-issued, and overlong approvals", async () => {
  const expired = await fixture(Date.now() - 180_000);
  await assert.rejects(verifyForPairedDevice(expired.env, expired.envelope, Date.now()));
  const future = await fixture(Date.now() + 120_000);
  await assert.rejects(verifyForPairedDevice(future.env, future.envelope, Date.now()));
  const long = await fixture();
  long.envelope.expires_at_ms = long.envelope.issued_at_ms + 120_001;
  await assert.rejects(verifyForPairedDevice(long.env, long.envelope, long.now));
});

test("rejects missing pin configuration and private or non-P-256 JWK material", async () => {
  const { env, envelope, now } = await fixture();
  delete env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK;
  await assert.rejects(verifyForPairedDevice(env, envelope, now));
  const privateKey = await fixture();
  privateKey.env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK = JSON.stringify({
    ...(await crypto.subtle.exportKey("jwk", (await crypto.subtle.generateKey(
      { name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"],
    )).privateKey)),
  });
  await assert.rejects(verifyForPairedDevice(privateKey.env, privateKey.envelope, privateKey.now));
});

test("rejects owner JWKs with a mismatched key ID, weak operations, unsupported metadata or malformed coordinates", async () => {
  const cases = [
    key => ({ ...key, kid: "another-key" }),
    key => ({ ...key, key_ops: ["sign"] }),
    key => ({ ...key, additional_private_metadata: "unexpected" }),
    key => ({ ...key, x: "A" }),
    key => ({ ...key, ext: false }),
  ];
  for (const mutate of cases) {
    const fixtureValue = await fixture();
    const jwk = JSON.parse(fixtureValue.env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK);
    fixtureValue.env.JARVIS_OWNER_APPROVAL_PUBLIC_KEY_JWK = JSON.stringify(mutate(jwk));
    await assert.rejects(
      verifyForPairedDevice(fixtureValue.env, fixtureValue.envelope, fixtureValue.now),
    );
  }
});

test("rejects malformed DER, non-canonical base64url, unknown fields, and invalid tool identifiers", async () => {
  const malformed = await fixture();
  malformed.envelope.signature = b64url(new Uint8Array([0x30, 0x01, 0x00]));
  await assert.rejects(verifyForPairedDevice(malformed.env, malformed.envelope, malformed.now));
  const padding = await fixture();
  padding.envelope.signature += "=";
  await assert.rejects(verifyForPairedDevice(padding.env, padding.envelope, padding.now));
  const extra = await fixture();
  extra.envelope.client_granted_scopes = ["owner:approval"];
  await assert.rejects(verifyForPairedDevice(extra.env, extra.envelope, extra.now));
  const badTool = await fixture();
  badTool.envelope.tool_name = "marketplace..submit";
  await assert.rejects(verifyForPairedDevice(badTool.env, badTool.envelope, badTool.now));
});

test("rejects non-object inputs, unsafe JSON numbers, and oversized canonical input", async () => {
  const arrayInput = await fixture();
  arrayInput.envelope.input = ["not", "an", "object"];
  await assert.rejects(verifyForPairedDevice(arrayInput.env, arrayInput.envelope, arrayInput.now));
  const unsafe = await fixture();
  unsafe.envelope.input = { amount: Number.MAX_SAFE_INTEGER + 1 };
  await assert.rejects(verifyForPairedDevice(unsafe.env, unsafe.envelope, unsafe.now));
  const oversized = await fixture();
  oversized.envelope.input = { text: "x".repeat(20_000) };
  await assert.rejects(verifyForPairedDevice(oversized.env, oversized.envelope, oversized.now));
});
