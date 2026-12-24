import test from "node:test";
import assert from "node:assert/strict";
import { SignJWT, exportJWK, generateKeyPair, generateSecret } from "jose";
import { createWorkerOidcVerifier } from "./src/oidc-auth.mjs";

const issuer = "https://oidc.cloudflare.com/accounts/0123456789abcdef0123456789abcdef";
const audience = "jarvis-official-page-egress-staging";
const workerId = "staging-worker-123456";
const jwksUrl = issuer + "/.well-known/jwks.json";

async function fixture({ claims = {}, tokenIssuer = issuer, tokenAudience = audience, tokenSubject = `worker:${workerId}`, algorithm = "ES256", expiry, notBefore } = {}) {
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
  const builder = new SignJWT({ execution: "deployed", ...claims })
    .setProtectedHeader({ alg: algorithm, kid: jwk.kid })
    .setIssuer(tokenIssuer)
    .setAudience(tokenAudience)
    .setSubject(tokenSubject)
    .setIssuedAt(now);
  if (notBefore !== undefined) builder.setNotBefore(notBefore);
  const token = await builder
    .setExpirationTime(expiry ?? now + 300)
    .sign(algorithm === "ES256" ? privateKey : await generateSecret(algorithm));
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
});
