import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";

const digest = async value => {
  const bytes = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(value));
  return Array.from(new Uint8Array(bytes), byte => byte.toString(16).padStart(2, "0")).join("");
};
const b64url = bytes => Buffer.from(bytes).toString("base64url");
const rawEcdsaToDer = raw => {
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

class PairingDb {
  constructor(deviceId, tokenHash) {
    this.devices = new Map([[deviceId, { device_id: deviceId, token_hash: tokenHash, revoked_at: null }]]);
    this.challenges = new Map();
    this.keys = new Map();
    this.nonces = new Set();
    this.dispatches = new Map();
    this.tasks = [];
    this.events = [];
    this.lastEventQuery = null;
  }
  async batch(statements) {
    // Model D1's transactional batch semantics for regression tests.
    const noncesBefore = new Set(this.nonces);
    const tasksBefore = [...this.tasks];
    const dispatchesBefore = new Map(this.dispatches);
    try {
      const results = [];
      for (const statement of statements) results.push(await statement.run());
      return results;
    } catch (error) {
      this.nonces = noncesBefore;
      this.tasks = tasksBefore;
      this.dispatches = dispatchesBefore;
      throw error;
    }
  }
  prepare(sql) {
    const db = this;
    let values = [];
    return {
      bind(...args) { values = args; return this; },
      async first() {
        if (sql.includes("SELECT id, action, status, created_at, claimed_at, completed_at, result_json FROM device_tasks")) {
          const row = db.tasks.find(task => task[0] === values[0] && task[1] === values[1]);
          return row ? { id: row[0], action: row[2], status: "queued", created_at: row[4], claimed_at: null, completed_at: null, result_json: null } : null;
        }
        if (sql.includes("SELECT payload_hash, task_id FROM device_mission_dispatches")) {
          return db.dispatches.get(values[0] + ":" + values[1]) || null;
        }
        if (sql.includes("SELECT nonce FROM device_dispatch_nonces")) {
          const nonceKey = values[0] + ":" + values[1];
          return db.nonces.has(nonceKey) ? { nonce: values[1] } : null;
        }
        if (sql.includes("SELECT token_hash, revoked_at FROM devices")) return db.devices.get(values[0]) || null;
        if (sql.includes("SELECT device_id, revoked_at FROM devices")) return db.devices.get(values[0]) || null;
        if (sql.includes("SELECT challenge_hash, expires_at, attempts")) return db.challenges.get(values[0]) || null;
        if (sql.includes("DELETE FROM device_pairing_challenges")) {
          const [id, hash, now] = values;
          const row = db.challenges.get(id);
          if (!row || row.challenge_hash !== hash || row.expires_at <= now) return null;
          db.challenges.delete(id);
          return { device_id: id };
        }
        if (sql.includes("SELECT public_key_jwk FROM device_app_keys")) return db.keys.get(values[0]) || null;
        return null;
      },
      async all() {
        if (sql.includes("SELECT event_type, details_json, created_at FROM task_events")) {
          db.lastEventQuery = sql;
          return { results: db.events || [] };
        }
        return { results: [] };
      },
      async run() {
        if (sql.includes("INSERT INTO device_pairing_challenges")) {
          const [id, hash, expires, created] = values;
          db.challenges.set(id, { challenge_hash: hash, expires_at: expires, attempts: 0, created_at: created });
        } else if (sql.includes("UPDATE device_pairing_challenges SET attempts")) {
          const row = db.challenges.get(values[0]);
          if (row) row.attempts++;
        } else if (sql.includes("INSERT INTO device_app_keys")) {
          const [id, public_key_jwk] = values;
          db.keys.set(id, { public_key_jwk, revoked_at: null });
        } else if (sql.includes("INSERT INTO device_dispatch_nonces")) {
          const nonceKey = values[0] + ":" + values[1];
          if (db.nonces.has(nonceKey)) throw new Error("D1_ERROR: constraint failed");
          db.nonces.add(nonceKey);
        } else if (sql.includes("INSERT OR IGNORE INTO device_mission_dispatches")) {
          const [deviceId, dispatchId, payloadHash, taskId, createdAt] = values;
          const key = deviceId + ":" + dispatchId;
          if (!db.dispatches.has(key)) db.dispatches.set(key, { payload_hash: payloadHash, task_id: taskId, created_at: createdAt });
        } else if (sql.includes("INTO device_tasks")) {
          if (db.failTaskInsert) throw new Error("simulated device_tasks insert failure");
          const taskId = values[0];
          if (!db.tasks.some(task => task[0] === taskId)) db.tasks.push(values);
        }
        return { success: true };
      },
    };
  }
}

const responseJson = async response => ({ status: response.status, body: await response.json() });
const makeRequest = (path, body, bearer) => new Request("https://jarvis.example" + path, {
  method: "POST",
  headers: { "Content-Type": "application/json", ...(bearer ? { Authorization: "Bearer " + bearer } : {}) },
  body: JSON.stringify(body),
});

test("pairing challenge is device-authenticated, one-time, and signed dispatch rejects replay", async () => {
  const deviceId = "termux-test-device";
  const deviceToken = "device-token-" + "d".repeat(48);
  const bootstrap = "bootstrap-" + "b".repeat(48);
  const db = new PairingDb(deviceId, await digest(deviceToken));
  const env = { DEVICE_DB: db, JARVIS_DEVICE_TOKEN: bootstrap, CHAT_LIMITER: { limit: async () => ({ success: true }) } };

  const challengeResult = await responseJson(await worker.fetch(
    makeRequest("/v1/device/pairing/challenge", { device_id: deviceId }, deviceToken), env,
  ));
  assert.equal(challengeResult.status, 200);
  assert.equal(challengeResult.body.ok, true);
  assert.equal(challengeResult.body.pairing_code.length >= 40, true);

  const pairKeys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const publicJwk = await crypto.subtle.exportKey("jwk", pairKeys.publicKey);
  const completed = await responseJson(await worker.fetch(
    makeRequest("/v1/device/pairing/complete", {
      device_id: deviceId, pairing_code: challengeResult.body.pairing_code, public_key: publicJwk,
    }), env,
  ));
  assert.equal(completed.status, 200);
  assert.equal(completed.body.paired, true);

  const now = Date.now();
  const nonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const payload = {
    operation: "start_or_resume_mission",
    mission: {
      id: "mission-123", goal: "Improve JARVIS", approved_by_user: true,
      created_at_ms: now - 1000, expires_at_ms: now + 60_000,
      max_changed_files: 10, max_build_minutes: 10,
      allowed_paths: ["app/src/main", "worker/src"],
    },
    max_tasks: 2,
  };
  const dispatchId = "mission-123";
  const signedObject = { device_id: deviceId, action: "self_improvement_workspace", dispatch_id: dispatchId, payload };
  const canonical = String(now) + "." + nonce + "." + JSON.stringify(signedObject);
  const signature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(canonical),
  ));
  const envelope = { ...signedObject, timestamp: now, nonce, signature };
  const first = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", envelope), env,
  ));
  assert.equal(first.status, 201);
  assert.equal(first.body.status, "queued");
  assert.equal(db.tasks.length, 1);
  assert.match(first.body.task_id, /^dispatch-[a-f0-9]{40}$/);
  assert.equal(first.body.dispatch_id, dispatchId);

  const pausePayload = { operation: "pause_mission", mission: { id: "mission-123" } };
  const pauseDispatchId = "pause-mission-123";
  const pauseSignedObject = {
    device_id: deviceId, action: "self_improvement_workspace",
    dispatch_id: pauseDispatchId, payload: pausePayload,
  };
  const pauseTimestamp = Date.now();
  const pauseNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const pauseCanonical = String(pauseTimestamp) + "." + pauseNonce + "." + JSON.stringify(pauseSignedObject);
  const pauseSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(pauseCanonical),
  ));
  const pauseDispatch = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", {
      ...pauseSignedObject, timestamp: pauseTimestamp, nonce: pauseNonce, signature: pauseSignature,
    }), env,
  ));
  assert.equal(pauseDispatch.status, 201);
  assert.equal(pauseDispatch.body.status, "queued");
  assert.equal(db.tasks.length, 2);
  assert.deepEqual(JSON.parse(db.tasks[1][3]), pausePayload);

  // A fresh signed nonce with the same stable dispatch ID and payload must
  // resolve to the original task rather than enqueue duplicate work.
  const retryDispatchNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const retryDispatchNow = Date.now();
  const retryDispatchCanonical = String(retryDispatchNow) + "." + retryDispatchNonce + "." + JSON.stringify(signedObject);
  const retryDispatchSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(retryDispatchCanonical),
  ));
  const sameDispatchRetry = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", { ...signedObject, timestamp: retryDispatchNow, nonce: retryDispatchNonce, signature: retryDispatchSignature }), env,
  ));
  assert.equal(sameDispatchRetry.status, 201);
  assert.equal(sameDispatchRetry.body.task_id, first.body.task_id);
  assert.equal(db.tasks.length, 2);

  db.events.push({
    event_type: "self_improvement_progress",
    details_json: JSON.stringify({ status: "running", phase: "validation" }),
    created_at: new Date().toISOString(),
  });
  const statusTimestamp = Date.now();
  const statusNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const statusCanonical = String(statusTimestamp) + "." + statusNonce + "." +
    JSON.stringify({ device_id: deviceId, task_id: first.body.task_id });
  const statusSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(statusCanonical),
  ));
  const statusUrl = new URL("https://jarvis.example/v1/device/tasks/status");
  statusUrl.searchParams.set("device_id", deviceId);
  statusUrl.searchParams.set("task_id", first.body.task_id);
  statusUrl.searchParams.set("timestamp", String(statusTimestamp));
  statusUrl.searchParams.set("nonce", statusNonce);
  statusUrl.searchParams.set("signature", statusSignature);
  const taskStatus = await worker.fetch(new Request(statusUrl, { method: "GET" }), env);
  const taskStatusBody = await taskStatus.json();
  assert.equal(taskStatus.status, 200);
  assert.equal(taskStatusBody.task.id, first.body.task_id);
  assert.equal(taskStatusBody.task.status, "queued");
  assert.equal(taskStatusBody.events.some(event => event.type === "self_improvement_progress"), true);
  assert.match(db.lastEventQuery, /SELECT dispatch_id FROM device_mission_dispatches/);

  const statusReplay = await worker.fetch(new Request(statusUrl, { method: "GET" }), env);
  assert.equal(statusReplay.status, 409);

  const replay = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", envelope), env,
  ));
  assert.equal(replay.status, 409);
  assert.match(replay.body.error, /nonce/);
  assert.equal(db.tasks.length, 2);

  // If task insertion fails inside the atomic batch, the nonce must roll back.
  const retryNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const retryNow = Date.now();
  const retryObject = {
    ...signedObject,
    dispatch_id: "mission-124",
    payload: { ...payload, mission: { ...payload.mission, id: "mission-124" } },
  };
  const retryCanonical = String(retryNow) + "." + retryNonce + "." + JSON.stringify(retryObject);
  const retrySignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(retryCanonical),
  ));
  const retryEnvelope = { ...retryObject, timestamp: retryNow, nonce: retryNonce, signature: retrySignature };
  db.failTaskInsert = true;
  const failedQueue = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", retryEnvelope), env,
  ));
  assert.equal(failedQueue.status, 503);
  assert.equal(db.nonces.has(deviceId + ":" + retryNonce), false);
  assert.equal(db.tasks.length, 2);

  // Retrying the exact same signed request succeeds because the nonce was rolled back.
  db.failTaskInsert = false;
  const retriedQueue = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", retryEnvelope), env,
  ));
  assert.equal(retriedQueue.status, 201);
  assert.equal(db.nonces.has(deviceId + ":" + retryNonce), true);
  assert.equal(db.tasks.length, 3);

  // Android Keystore ECDSA signatures are ASN.1 DER encoded; verify that
  // the Worker accepts the DER representation as well as WebCrypto's raw form.
  const derNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const derNow = Date.now();
  const derObject = {
    ...signedObject,
    dispatch_id: "mission-125",
    payload: { ...payload, mission: { ...payload.mission, id: "mission-125" } },
  };
  const derCanonical = String(derNow) + "." + derNonce + "." + JSON.stringify(derObject);
  const rawDerSignature = await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey,
    new TextEncoder().encode(derCanonical),
  );
  const derEnvelope = {
    ...derObject, timestamp: derNow, nonce: derNonce,
    signature: b64url(rawEcdsaToDer(new Uint8Array(rawDerSignature))),
  };
  const derDispatch = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", derEnvelope), env,
  ));
  assert.equal(derDispatch.status, 201);
  assert.equal(db.tasks.length, 4);
});

test("pairing completion rejects a wrong code and never accepts private JWK material", async () => {
  const deviceId = "termux-test-device";
  const deviceToken = "device-token-" + "d".repeat(48);
  const db = new PairingDb(deviceId, await digest(deviceToken));
  const env = { DEVICE_DB: db, JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48), CHAT_LIMITER: { limit: async () => ({ success: true }) } };
  const challenge = await worker.fetch(makeRequest("/v1/device/pairing/challenge", { device_id: deviceId }, deviceToken), env);
  const challengeBody = await challenge.json();
  assert.equal(challenge.status, 200);

  const wrong = await worker.fetch(makeRequest("/v1/device/pairing/complete", {
    device_id: deviceId, pairing_code: "x".repeat(43),
    public_key: { kty: "EC", crv: "P-256", x: "x", y: "y" },
  }), env);
  assert.equal(wrong.status, 401);

  const withPrivateKey = await worker.fetch(makeRequest("/v1/device/pairing/complete", {
    device_id: deviceId, pairing_code: challengeBody.pairing_code,
    public_key: { kty: "EC", crv: "P-256", x: "x", y: "y", d: "private-material" },
  }), env);
  assert.equal(withPrivateKey.status, 400);
});


test("pairing challenge locks after five failures and rejects expired codes", async () => {
  const deviceId = "termux-lockout-device";
  const deviceToken = "device-token-" + "l".repeat(48);
  const db = new PairingDb(deviceId, await digest(deviceToken));
  const env = { DEVICE_DB: db, JARVIS_DEVICE_TOKEN: "bootstrap-" + "b".repeat(48), CHAT_LIMITER: { limit: async () => ({ success: true }) } };
  const challengeResponse = await worker.fetch(makeRequest(
    "/v1/device/pairing/challenge", { device_id: deviceId }, deviceToken,
  ), env);
  const challenge = await challengeResponse.json();
  assert.equal(challengeResponse.status, 200);

  for (let attempt = 0; attempt < 5; attempt++) {
    const wrong = await worker.fetch(makeRequest("/v1/device/pairing/complete", {
      device_id: deviceId,
      pairing_code: "wrong-code-" + String(attempt).padStart(2, "0") + "x".repeat(40),
      public_key: { kty: "EC", crv: "P-256", x: "x", y: "y" },
    }), env);
    assert.equal(wrong.status, 401);
  }
  const locked = await worker.fetch(makeRequest("/v1/device/pairing/complete", {
    device_id: deviceId,
    pairing_code: challenge.pairing_code,
    public_key: { kty: "EC", crv: "P-256", x: "x", y: "y" },
  }), env);
  assert.equal(locked.status, 410);

  const freshResponse = await worker.fetch(makeRequest(
    "/v1/device/pairing/challenge", { device_id: deviceId }, deviceToken,
  ), env);
  const fresh = await freshResponse.json();
  db.challenges.get(deviceId).expires_at = new Date(Date.now() - 1000).toISOString();
  const expired = await worker.fetch(makeRequest("/v1/device/pairing/complete", {
    device_id: deviceId,
    pairing_code: fresh.pairing_code,
    public_key: { kty: "EC", crv: "P-256", x: "x", y: "y" },
  }), env);
  assert.equal(expired.status, 410);
});


test("Android can signed-dispatch only fixed Firecracker execution envelopes to a paired host", async () => {
  const deviceId = "dedicated-firecracker-host";
  const deviceToken = "host-device-token-" + "h".repeat(48);
  const bootstrap = "bootstrap-" + "b".repeat(48);
  const db = new PairingDb(deviceId, await digest(deviceToken));
  const env = { DEVICE_DB: db, JARVIS_DEVICE_TOKEN: bootstrap, CHAT_LIMITER: { limit: async () => ({ success: true }) } };
  const pairKeys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const ownerKeys = await crypto.subtle.generateKey({ name: "ECDSA", namedCurve: "P-256" }, true, ["sign", "verify"]);
  const ownerApprovalRaw = new Uint8Array(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, ownerKeys.privateKey,
    new TextEncoder().encode("exact owner-approved mission payload"),
  ));
  const ownerApprovalDer = rawEcdsaToDer(ownerApprovalRaw);
  const publicJwk = await crypto.subtle.exportKey("jwk", pairKeys.publicKey);
  db.keys.set(deviceId, { public_key_jwk: JSON.stringify(publicJwk), revoked_at: null });

  const now = Date.now();
  const payload = {
    base_revision: "a".repeat(40),
    checks: ["python_compile"],
    profiles: ["python-compile"],
    mission: {
      id: "mission-host-001",
      approved_by_user: true,
      tasks: [{ id: "task-host-001" }],
      execution_approval: {
        schema_version: 1,
        owner_id: "owner-1",
        mission_id: "mission-host-001",
        attempt_id: "attempt-host-001",
        task_id: "task-host-001",
        workspace_digest: "b".repeat(64),
        fencing_token: "c".repeat(64),
        command_profile: "python-compile",
        allowed_paths: ["worker/src", "worker/test"],
        resource_limits: {
          cpu_millis: 1000,
          memory_bytes: 536870912,
          disk_bytes: 1073741824,
          pids: 32,
          wall_clock_ms: 60000,
          output_bytes: 65536,
        },
        network_policy: "deny_all",
        issued_at_ms: now - 1000,
        expires_at_ms: now + 5 * 60 * 1000,
        signing_key_id: "jarvis-owner-p256-test",
        signature: b64url(ownerApprovalDer),
      },
    },
  };
  const dispatchId = "host-mission-host-001";
  const signedObject = { device_id: deviceId, action: "firecracker_execution", dispatch_id: dispatchId, payload };
  const timestamp = now;
  const nonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const canonical = String(timestamp) + "." + nonce + "." + JSON.stringify(signedObject);
  const signature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(canonical),
  ));
  const accepted = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", { ...signedObject, timestamp, nonce, signature }), env,
  ));
  assert.equal(accepted.status, 201);
  assert.equal(accepted.body.status, "queued");
  assert.equal(db.tasks.length, 1);
  assert.equal(db.tasks[0][1], deviceId);
  assert.equal(db.tasks[0][2], "firecracker_execution");
  assert.deepEqual(JSON.parse(db.tasks[0][3]), payload);

  // Android's owner key emits canonical ASN.1 DER. The 64-byte raw P1363
  // representation is a different format and must never enter the host queue.
  const rawOwnerPayload = {
    ...payload,
    mission: {
      ...payload.mission,
      execution_approval: {
        ...payload.mission.execution_approval,
        signature: b64url(new Uint8Array(64).fill(1)),
      },
    },
  };
  const rawOwnerObject = {
    ...signedObject, dispatch_id: "host-mission-host-raw-owner-signature", payload: rawOwnerPayload,
  };
  const rawOwnerTimestamp = Date.now();
  const rawOwnerNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const rawOwnerCanonical = String(rawOwnerTimestamp) + "." + rawOwnerNonce + "." + JSON.stringify(rawOwnerObject);
  const rawOwnerDispatchSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey,
    new TextEncoder().encode(rawOwnerCanonical),
  ));
  const rawOwnerRejected = await responseJson(await worker.fetch(makeRequest(
    "/v1/device/tasks/signed",
    { ...rawOwnerObject, timestamp: rawOwnerTimestamp, nonce: rawOwnerNonce, signature: rawOwnerDispatchSignature },
  ), env));
  assert.equal(rawOwnerRejected.status, 400);
  assert.equal(db.tasks.length, 1);

  const badPayload = { ...payload, profiles: ["arbitrary-shell"] };
  const badObject = { ...signedObject, dispatch_id: "host-mission-host-002", payload: badPayload };
  const badTimestamp = Date.now();
  const badNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const badCanonical = String(badTimestamp) + "." + badNonce + "." + JSON.stringify(badObject);
  const badSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(badCanonical),
  ));
  const rejected = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", { ...badObject, timestamp: badTimestamp, nonce: badNonce, signature: badSignature }), env,
  ));
  assert.equal(rejected.status, 400);
  assert.equal(db.tasks.length, 1);

  for (const [index, paths] of [
    [4, [".ssh/id_ed25519"]],
    [5, ["worker/src", "Worker/SRC"]],
    [6, [".env.production"]],
    [7, ["worker/keys/owner.pem"]],
    [8, ["secrets/token.txt"]],
  ]) {
    const unsafePayload = {
      ...payload,
      mission: {
        ...payload.mission,
        execution_approval: {
          ...payload.mission.execution_approval,
          allowed_paths: paths,
        },
      },
    };
    const unsafeObject = { ...signedObject, dispatch_id: `host-mission-host-00${index}`, payload: unsafePayload };
    const unsafeTimestamp = Date.now();
    const unsafeNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
    const unsafeCanonical = String(unsafeTimestamp) + "." + unsafeNonce + "." + JSON.stringify(unsafeObject);
    const unsafeSignature = b64url(await crypto.subtle.sign(
      { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(unsafeCanonical),
    ));
    const unsafe = await responseJson(await worker.fetch(
      makeRequest("/v1/device/tasks/signed", {
        ...unsafeObject, timestamp: unsafeTimestamp, nonce: unsafeNonce, signature: unsafeSignature,
      }), env,
    ));
    assert.equal(unsafe.status, 400);
    assert.equal(db.tasks.length, 1);
  }

  const malformedApprovalPayload = {
    ...payload,
    mission: {
      ...payload.mission,
      execution_approval: {
        ...payload.mission.execution_approval,
        signature: "not-a-valid-ed25519-signature",
      },
    },
  };
  const malformedApprovalObject = {
    ...signedObject, dispatch_id: "host-mission-host-006", payload: malformedApprovalPayload,
  };
  const malformedTimestamp = Date.now();
  const malformedNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const malformedCanonical = String(malformedTimestamp) + "." + malformedNonce + "." + JSON.stringify(malformedApprovalObject);
  const malformedSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(malformedCanonical),
  ));
  const malformedApproval = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", {
      ...malformedApprovalObject, timestamp: malformedTimestamp, nonce: malformedNonce, signature: malformedSignature,
    }), env,
  ));
  assert.equal(malformedApproval.status, 400);
  assert.equal(db.tasks.length, 1);

  const expiredPayload = {
    ...payload,
    mission: {
      ...payload.mission,
      execution_approval: {
        ...payload.mission.execution_approval,
        expires_at_ms: now - 1,
      },
    },
  };
  const expiredObject = { ...signedObject, dispatch_id: "host-mission-host-003", payload: expiredPayload };
  const expiredTimestamp = Date.now();
  const expiredNonce = b64url(crypto.getRandomValues(new Uint8Array(24)));
  const expiredCanonical = String(expiredTimestamp) + "." + expiredNonce + "." + JSON.stringify(expiredObject);
  const expiredSignature = b64url(await crypto.subtle.sign(
    { name: "ECDSA", hash: "SHA-256" }, pairKeys.privateKey, new TextEncoder().encode(expiredCanonical),
  ));
  const expired = await responseJson(await worker.fetch(
    makeRequest("/v1/device/tasks/signed", {
      ...expiredObject, timestamp: expiredTimestamp, nonce: expiredNonce, signature: expiredSignature,
    }), env,
  ));
  assert.equal(expired.status, 400);
  assert.equal(db.tasks.length, 1);
});
