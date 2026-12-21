import test from "node:test";
import assert from "node:assert/strict";
import { timingSafeEqual } from "node:crypto";

// Cloudflare Workers exposes this on SubtleCrypto; Node exposes the equivalent
// constant-time primitive on node:crypto. Keep the production code on the
// Workers API and adapt only this Node-based unit-test runtime.
if (typeof crypto.subtle.timingSafeEqual !== "function") {
  Object.defineProperty(crypto.subtle, "timingSafeEqual", {
    configurable: true,
    value: (left, right) => timingSafeEqual(left, right),
  });
}
import { artifactBearerTokenMatchesDigest } from "../src/income_artifact_store.ts";

async function sha256Hex(value) {
  const digest = new Uint8Array(await crypto.subtle.digest(
    "SHA-256",
    new TextEncoder().encode(value),
  ));
  return Array.from(digest, byte => byte.toString(16).padStart(2, "0")).join("");
}

test("artifact bearer token matches only its exact stored SHA-256 digest", async () => {
  const token = "one-time-artifact-token";
  const digest = await sha256Hex(token);

  assert.equal(await artifactBearerTokenMatchesDigest(token, digest), true);
  assert.equal(await artifactBearerTokenMatchesDigest(token + "-different", digest), false);
  assert.equal(await artifactBearerTokenMatchesDigest("", digest), false);
});

test("artifact bearer token verification rejects malformed or wrong-length stored digests", async () => {
  const token = "one-time-artifact-token";

  for (const digest of ["", "not-a-digest", "a".repeat(63), "a".repeat(65), "g".repeat(64)]) {
    await assert.doesNotReject(() => artifactBearerTokenMatchesDigest(token, digest));
    assert.equal(await artifactBearerTokenMatchesDigest(token, digest), false);
  }
});
