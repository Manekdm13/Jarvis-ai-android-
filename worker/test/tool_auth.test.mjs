import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

class ToolAuthDb {
  constructor(deviceId, publicJwk) {
    this.deviceId = deviceId;
    this.publicJwk = publicJwk;
    this.nonces = new Set();
    this.permissions = [];
  }
  prepare(sql) {
    const db = this;
    let values = [];
    return {
      bind(...args) { values = args; return this; },
      async first() {
        if (sql.includes("SELECT device_id, revoked_at FROM devices")) {
          return values[0] === db.deviceId ? { device_id: db.deviceId, revoked_at: null } : null;
        }
        if (sql.includes("SELECT public_key_jwk FROM device_app_keys")) {
          return values[0] === db.deviceId ? { public_key_jwk: JSON.stringify(db.publicJwk) } : null;
        }
        return null;
      },
      async all() {
        if (sql.includes("SELECT scope FROM device_tool_permissions")) {
          return { results: db.permissions.map(scope => ({ scope })) };
        }
        return { results: [] };
      },
      async run() {
        if (sql.includes("INSERT INTO device_dispatch_nonces")) {
          const key = values[0] + ":" + values[1];
          if (db.nonces.has(key)) throw new Error("nonce replay");
          db.nonces.add(key);
        }
        return { success: true };
      },
    };
  }
}

const b64url = bytes => Buffer.from(bytes).toString("base64url");
const request = (body) => new Request("https://jarvis.example/v1/device/tools/signed", {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
async function signedEnvelope(keys, deviceId, tool, input, nonce = b64url(crypto.getRandomValues(new Uint8Array(24)))) {
  const timestamp = Date.now();
  const signedObject = { device_id: deviceId, action: "tool_execution", tool, input };
  const canonical = timestamp + "." + nonce + "." + JSON.stringify(signedObject);
  const signature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, keys.privateKey, new TextEncoder().encode(canonical),
  ));
  return { ...signedObject, timestamp, nonce, signature };
}

test("paired Android signature authenticates tool execution and D1 supplies permissions", async () => {
  const deviceId = "paired-android";
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const db = new ToolAuthDb(deviceId, publicJwk);
  const env = {
    DEVICE_DB: db,
    JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48),
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
  const envelope = await signedEnvelope(keys, deviceId, "math.calculate", { expression: "(7 + 5) * 3" });
  const response = await worker.fetch(request(envelope), env);
  const body = await response.json();
  assert.equal(response.status, 200);
  assert.equal(body.ok, true);
  assert.equal(body.authenticatedDevice, deviceId);
  assert.equal(body.result.data.result, 36);
  assert.equal(db.nonces.size, 1);
});

test("signed tool requests reject tampering and nonce replay", async () => {
  const deviceId = "paired-android";
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const db = new ToolAuthDb(deviceId, publicJwk);
  const env = {
    DEVICE_DB: db,
    JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48),
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
  const original = await signedEnvelope(keys, deviceId, "math.calculate", { expression: "2 + 2" });
  const tampered = { ...original, input: { expression: "999 + 1" } };
  const rejected = await worker.fetch(request(tampered), env);
  assert.equal(rejected.status, 401);
  const first = await worker.fetch(request(original), env);
  assert.equal(first.status, 200);
  const replay = await worker.fetch(request(original), env);
  assert.equal(replay.status, 409);
});

test("model-supplied permission claims cannot enable unregistered tools", async () => {
  const deviceId = "paired-android";
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const db = new ToolAuthDb(deviceId, publicJwk);
  db.permissions = ["system:shell"];
  const env = {
    DEVICE_DB: db,
    JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48),
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
  const envelope = await signedEnvelope(keys, deviceId, "system.shell", { command: "whoami" });
  envelope.grantedScopes = ["system:shell"];
  envelope.approved = true;
  // Re-sign the altered envelope's actual signed fields; extra permission claims
  // are ignored and the server allowlist still blocks this tool.
  const body = await worker.fetch(request(envelope), env);
  assert.equal(body.status, 403);
  const result = await body.json();
  assert.match(result.error, /not enabled/);
});

test("unpaired device cannot execute tools", async () => {
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const db = new ToolAuthDb("different-device", publicJwk);
  const env = {
    DEVICE_DB: db,
    JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48),
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
  const envelope = await signedEnvelope(keys, "unpaired-device", "math.calculate", { expression: "1 + 1" });
  const response = await worker.fetch(request(envelope), env);
  assert.equal(response.status, 403);
});

test("signed tool requests reject stale timestamps before consuming a nonce", async () => {
  const deviceId = "paired-android";
  const keys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", keys.publicKey);
  const db = new ToolAuthDb(deviceId, publicJwk);
  const env = {
    DEVICE_DB: db,
    JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48),
    CHAT_LIMITER: { limit: async () => ({ success: true }) },
  };
  const envelope = await signedEnvelope(keys, deviceId, "math.calculate", { expression: "3 * 3" });
  envelope.timestamp = Date.now() - 120_000;
  const response = await worker.fetch(request(envelope), env);
  assert.equal(response.status, 400);
  assert.equal(db.nonces.size, 0);
});
