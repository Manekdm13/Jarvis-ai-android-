import test from "node:test";
import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import assert from "node:assert/strict";
import { SignJWT, exportJWK, generateKeyPair, generateSecret } from "jose";
import { createPinnedJwksFetcher, createWorkerOidcVerifier } from "./src/oidc-auth.mjs";
import { createEgressServer } from "./src/server.mjs";
import { createNonceStore } from "./src/nonce-store.mjs";

const issuer = "https://oidc.cloudflare.com/accounts/0123456789abcdef0123456789abcdef";
const audience = "jarvis-official-page-egress-staging";
const workerId = "1234567890abcdef1234567890abcdef";
const jwksUrl = issuer + "/.well-known/jwks.json";

async function fixture({ claims = {}, tokenIssuer = issuer, tokenAudience = audience, tokenSubject = `worker:${workerId}`, algorithm = "ES256", expiry, notBefore, omitClaims = [] } = {}) {
  const { privateKey, publicKey } = await generateKeyPair("ES256");
  const jwk = await exportJWK(publicKey);
  jwk.kid = "staging-test-key";
  jwk.alg = "ES256";
  jwk.use = "sig";
  let fetchCalls = 0;
  const fetchImpl = async (input, init = {}) => {
    const url = input instanceof Request ? new URL(input.url) : new URL(String(input));
    assert.equal(url.href, jwksUrl);
    assert.equal(String(init.method || "GET").toUpperCase(), "GET");
    assert.equal(init.body, undefined);
    fetchCalls++;
    return new Response(JSON.stringify({ keys: [jwk] }), {
      status: 200,
      headers: { "content-type": "application/json" },
    });
  };
  const now = Math.floor(Date.now() / 1000);
  const payload = {};
  if (!omitClaims.includes("worker_id")) payload.worker_id = workerId;
  if (!omitClaims.includes("jti")) payload.jti = randomUUID();
  if (!omitClaims.includes("execution")) payload.execution = "deployed";
  Object.assign(payload, claims);
  const builder = new SignJWT(payload)
    .setProtectedHeader({ alg: algorithm, kid: jwk.kid });
  if (!omitClaims.includes("iss")) builder.setIssuer(tokenIssuer);
  if (!omitClaims.includes("aud")) builder.setAudience(tokenAudience);
  if (!omitClaims.includes("sub")) builder.setSubject(tokenSubject);
  if (!omitClaims.includes("iat")) builder.setIssuedAt(now);
  if (!omitClaims.includes("nbf")) builder.setNotBefore(notBefore ?? now);
  if (!omitClaims.includes("exp")) builder.setExpirationTime(expiry ?? now + 300);
  const token = await builder.sign(algorithm === "ES256" ? privateKey : await generateSecret(algorithm));
  const verify = createWorkerOidcVerifier({
    issuer,
    audience,
    workerId,
    fetchImpl,
    clockTolerance: 0,
  });
  return { token, verify, get fetchCalls() { return fetchCalls; } };
}

test("accepts a Cloudflare OIDC token for the exact deployed staging Worker", async () => {
  const { token, verify } = await fixture();
  const payload = await verify(token);
  assert.equal(payload.iss, issuer);
  assert.equal(payload.aud, audience);
  assert.equal(payload.sub, `worker:${workerId}`);
  assert.equal(payload.execution, "deployed");
});

test("rejects a token from another issuer", async () => {
  const { token, verify } = await fixture({ tokenIssuer: "https://oidc.cloudflare.com/accounts/ffffffffffffffffffffffffffffffff" });
  await assert.rejects(verify(token));
});

test("rejects a token minted for another audience", async () => {
  const { token, verify } = await fixture({ tokenAudience: "another-private-api" });
  await assert.rejects(verify(token));
});

test("rejects a token from another Worker identity", async () => {
  const { token, verify } = await fixture({ tokenSubject: "worker:another-worker" });
  await assert.rejects(verify(token));
});

test("rejects Preview execution even when the Worker subject matches", async () => {
  const { token, verify } = await fixture({ claims: { execution: "preview" } });
  await assert.rejects(verify(token), /execution|identity|unauthorized/i);
});

test("rejects expired tokens", async () => {
  const now = Math.floor(Date.now() / 1000);
  const { token, verify } = await fixture({ expiry: now - 10, notBefore: now - 20 });
  await assert.rejects(verify(token));
});

test("rejects tokens that are not yet valid", async () => {
  const now = Math.floor(Date.now() / 1000);
  const { token, verify } = await fixture({ notBefore: now + 60 });
  await assert.rejects(verify(token));
});

test("rejects signing algorithms other than ES256", async () => {
  const { token, verify } = await fixture({ algorithm: "HS256" });
  await assert.rejects(verify(token));
});

test("fails closed when the pinned JWKS fetcher cannot retrieve signing keys", async () => {
  const { privateKey } = await generateKeyPair("ES256");
  const token = await new SignJWT({ execution: "deployed" })
    .setProtectedHeader({ alg: "ES256", kid: "missing-key" })
    .setIssuer(issuer)
    .setAudience(audience)
    .setSubject(`worker:${workerId}`)
    .setIssuedAt()
    .setExpirationTime("5m")
    .sign(privateKey);
  const verify = createWorkerOidcVerifier({
    issuer,
    audience,
    workerId,
    fetchImpl: async () => new Response("unavailable", { status: 503 }),
  });
  await assert.rejects(verify(token));
});

test("rejects malformed or mismatched OIDC verifier configuration", async () => {
  assert.throws(() => createWorkerOidcVerifier({
    issuer: "https://example.com/",
    audience,
    workerId,
    fetchImpl: async () => new Response("{}"),
  }));
  assert.throws(() => createWorkerOidcVerifier({
    issuer,
    audience: "",
    workerId,
    fetchImpl: async () => new Response("{}"),
  }));
  assert.throws(() => createWorkerOidcVerifier({
    issuer,
    audience,
    workerId: "",
    fetchImpl: async () => new Response("{}"),
  }));
  assert.throws(() => createWorkerOidcVerifier({
    issuer,
    audience,
    workerId: "staging-worker-123456",
    fetchImpl: async () => new Response("{}"),
  }));
});


test("pinned JWKS fetcher permits only the exact account JWKS GET and bounds the response", async () => {
  const calls = [];
  const fetcher = createPinnedJwksFetcher({
    issuer,
    fetchPinned: async (url, options) => {
      calls.push({ url, options });
      return {
        finalUrl: url,
        statusCode: 200,
        contentType: "application/json",
        body: Buffer.from(JSON.stringify({ keys: [] })),
      };
    },
  });
  const response = await fetcher(new URL(jwksUrl), { method: "GET" });
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("content-type"), "application/json");
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, jwksUrl);
  assert.equal(calls[0].options.maxBytes, 64 * 1024);
  assert.equal(calls[0].options.timeoutMs, 5_000);
  assert.equal(calls[0].options.maxRedirects, 0);
  assert.deepEqual(calls[0].options.allowedMediaTypes, ["application/json", "application/jwk-set+json"]);
  await assert.rejects(fetcher("https://attacker.example/.well-known/jwks.json", { method: "GET" }));
  await assert.rejects(fetcher(jwksUrl, { method: "POST" }));
  assert.equal(calls.length, 1);
});

test("nonce store atomically consumes request nonce and normalized OIDC jti", async () => {
  const store = await createNonceStore();
  const requestNonce = "a".repeat(32);
  const tokenJti = "b".repeat(32);
  const freshNonce = "c".repeat(32);
  try {
    assert.equal(await store.consumeMany([requestNonce, tokenJti]), "valid");
    assert.equal(await store.consume(tokenJti), "replay");
    assert.equal(await store.consumeMany([freshNonce, tokenJti]), "replay");
    // A failed multi-key consume must not partially reserve its other key.
    assert.equal(await store.consume(freshNonce), "valid");
  } finally {
    await store.close();
  }
});

test("durable replay store persists the request nonce and OIDC jti as one record across restart", async () => {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-jti-"));
  const file = join(directory, "nonces.jsonl");
  const requestNonce = "a".repeat(32);
  const tokenJti = "b".repeat(32);
  const freshNonce = "c".repeat(32);
  try {
    const first = await createNonceStore(file);
    assert.equal(await first.consumeMany([requestNonce, tokenJti]), "valid");
    await first.close();

    const [line] = (await readFile(file, "utf8")).trim().split("\n");
    const durableRecord = JSON.parse(line);
    assert.deepEqual(Object.keys(durableRecord).sort(), ["expiry", "nonces"]);
    assert.deepEqual(durableRecord.nonces, [requestNonce, tokenJti]);

    const restarted = await createNonceStore(file);
    try {
      assert.equal(await restarted.consume(tokenJti), "replay");
      assert.equal(await restarted.consumeMany([freshNonce, tokenJti]), "replay");
      assert.equal(await restarted.consume(freshNonce), "valid");
    } finally {
      await restarted.close();
    }
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("a torn durable multi-key replay record fails closed on restart", async () => {
  const directory = await mkdtemp(join(tmpdir(), "jarvis-egress-torn-jti-"));
  const file = join(directory, "nonces.jsonl");
  try {
    await writeFile(file, '{"nonces":["' + "a".repeat(32) + '"],"expiry":', { mode: 0o600 });
    await assert.rejects(createNonceStore(file), /malformed data/i);
  } finally {
    await rm(directory, { recursive: true, force: true });
  }
});

test("nonce entries remain retained for the five-minute OIDC token lifetime plus margin", async () => {
  let now = 1_700_000_000_000;
  const store = await createNonceStore(undefined, () => now);
  const nonce = "b".repeat(32);
  try {
    assert.equal(await store.consume(nonce, now), "valid");
    now += 359_000;
    assert.equal(await store.consume(nonce, now), "replay");
  } finally {
    await store.close();
  }
});

const TEST_WORKER_TOKEN = "header.payload.signature";
const TEST_WORKER_ID = "staging-worker-123456";

function workerHeaders(nonce = "c".repeat(32), token = TEST_WORKER_TOKEN) {
  return {
    "content-type": "application/json",
    authorization: "Bearer " + token,
    "x-jarvis-request-nonce": nonce,
  };
}

async function withOidcServer(options, run) {
  const server = createEgressServer({
    allowInsecureTestTransport: true,
    verifyWorkerToken: async (token) => {
      if (token !== TEST_WORKER_TOKEN) throw new Error("Invalid token");
      return { sub: "worker:" + TEST_WORKER_ID, execution: "deployed", jti: "00000000-0000-4000-8000-000000000099" };
    },
    fetchPage: async (url) => ({
      finalUrl: url,
      statusCode: 200,
      contentType: "text/plain",
      body: Buffer.from("ok"),
    }),
    ...options,
  });
  await new Promise((resolve) => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  try {
    await run("http://127.0.0.1:" + address.port);
  } finally {
    await new Promise((resolve) => server.close(resolve));
  }
}

test("Node egress accepts only a verified Worker bearer token and one-time nonce", async () => {
  await withOidcServer({}, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const valid = await fetch(base + "/v1/read", { method: "POST", headers: workerHeaders(), body });
    assert.equal(valid.status, 200);
    assert.equal(await valid.text(), "ok");

    const invalid = await fetch(base + "/v1/read", {
      method: "POST",
      headers: workerHeaders("d".repeat(32), "invalid.token.value"),
      body,
    });
    assert.equal(invalid.status, 401);

    const missing = workerHeaders("e".repeat(32));
    delete missing.authorization;
    const noBearer = await fetch(base + "/v1/read", { method: "POST", headers: missing, body });
    assert.equal(noBearer.status, 401);
  });
});

test("Node egress rejects duplicate request nonces before a second fetch", async () => {
  let calls = 0;
  await withOidcServer({
    fetchPage: async (url) => {
      calls++;
      return { finalUrl: url, statusCode: 200, contentType: "text/plain", body: Buffer.from("ok") };
    },
  }, async (base) => {
    const body = JSON.stringify({ url: "https://docs.example.com/" });
    const headers = workerHeaders("f".repeat(32));
    assert.equal((await fetch(base + "/v1/read", { method: "POST", headers, body })).status, 200);
    assert.equal((await fetch(base + "/v1/read", { method: "POST", headers, body })).status, 409);
    assert.equal(calls, 1);
  });
});

test("requires Cloudflare's complete OIDC lifetime and identity claim set", async () => {
  for (const claim of ["exp", "iat", "nbf", "jti", "iss", "aud", "sub", "worker_id", "execution"]) {
    const { token, verify } = await fixture({ omitClaims: [claim] });
    const decoded = JSON.parse(Buffer.from(token.split(".")[1], "base64url").toString("utf8"));
    assert.equal(Object.hasOwn(decoded, claim), false, "the negative fixture must omit " + claim);
    await assert.rejects(verify(token), new RegExp(claim + "|identity|unauthorized", "i"));
  }
});

test("rejects mismatched Worker ID, malformed JWT ID, and non-Cloudflare token lifetime", async () => {
  const mismatchedWorker = await fixture({ claims: { worker_id: "another-worker" } });
  await assert.rejects(mismatchedWorker.verify(mismatchedWorker.token), /identity|unauthorized/i);

  const malformedJti = await fixture({ claims: { jti: "not-a-uuid" } });
  await assert.rejects(malformedJti.verify(malformedJti.token), /identity|unauthorized/i);

  const wrongLifetime = await fixture({ expiry: Math.floor(Date.now() / 1000) + 600 });
  await assert.rejects(wrongLifetime.verify(wrongLifetime.token), /identity|unauthorized/i);
});
