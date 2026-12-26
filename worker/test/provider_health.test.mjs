import test from "node:test";
import assert from "node:assert/strict";
import {
  classifyProviderFailure,
  providerCooldownMs,
  providerConfigFingerprint,
  providerCanAttempt,
  recordProviderFailure,
  recordProviderSuccess,
  providerHealthSummary,
} from "../src/provider_health.ts";

function memoryDb() {
  const rows = new Map();
  return {
    rows,
    prepare(sql) {
      let values = [];
      const statement = {
        bind(...args) { values = args; return statement; },
        async first() {
          if (!sql.startsWith("SELECT")) return null;
          const row = rows.get(values[0]);
          return row ? { ...row } : null;
        },
        async run() {
          if (!sql.startsWith("INSERT")) return {};
          rows.set(values[0], {
            provider: values[0], config_fingerprint: values[1], status: values[2],
            failure_count: values[3], cooldown_until_ms: values[4],
            last_error_class: values[5], last_latency_ms: values[6],
            last_success_at_ms: values[7], updated_at_ms: values[8],
          });
          return {};
        },
      };
      return statement;
    },
  };
}

test("provider errors are classified without storing provider response bodies", () => {
  assert.equal(classifyProviderFailure(new Error("Gemini HTTP 401: invalid key")), "auth");
  assert.equal(classifyProviderFailure(new Error("Gemini HTTP 400: API_KEY_INVALID")), "auth");
  assert.equal(classifyProviderFailure(new Error("Google API key not valid. Please pass a valid API key.")), "auth");
  assert.equal(classifyProviderFailure(new Error("Groq HTTP 429: quota exhausted")), "rate_limit");
  assert.equal(classifyProviderFailure(new Error("provider HTTP 503")), "transient");
  assert.equal(classifyProviderFailure(new Error("request timed out")), "transient");
  assert.equal(classifyProviderFailure(new Error("empty response")), "provider_error");
});

test("cooldowns are bounded and authentication failures require config change", () => {
  assert.equal(providerCooldownMs("auth", 1), Number.POSITIVE_INFINITY);
  assert.equal(providerCooldownMs("rate_limit", 9), 60_000);
  assert.equal(providerCooldownMs("transient", 1), 15_000);
  assert.equal(providerCooldownMs("transient", 20), 5 * 60_000);
});

test("401 disables a provider until its model or credential fingerprint changes", async () => {
  const db = memoryDb();
  const first = await providerConfigFingerprint("gemini", "gemini-model-a", "test-invalid-key");
  await recordProviderFailure(db, "gemini", first, new Error("Gemini HTTP 401: invalid key"), 1000);
  assert.deepEqual(await providerCanAttempt(db, "gemini", first, 1001), {
    allowed: false, reason: "provider credentials or configuration need attention",
  });
  const changed = await providerConfigFingerprint("gemini", "gemini-model-a", "replacement-key");
  assert.deepEqual(await providerCanAttempt(db, "gemini", changed, 1002), { allowed: true });
  assert.equal(db.rows.get("gemini").status, "disabled", "the old configuration's failure must not be rewritten as success");
  const [newConfigSummary] = await providerHealthSummary(db, ["gemini"], { gemini: changed }, 1003);
  assert.equal(newConfigSummary.status, "unknown", "a changed credential is eligible for a test but is not healthy until inference succeeds");
});

test("429 cooldown expires and successful inference resets health", async () => {
  const db = memoryDb();
  const fingerprint = await providerConfigFingerprint("groq", "model", "key");
  await recordProviderFailure(db, "groq", fingerprint, new Error("Groq HTTP 429"), 5000);
  assert.equal((await providerCanAttempt(db, "groq", fingerprint, 5001)).allowed, false);
  assert.equal((await providerCanAttempt(db, "groq", fingerprint, 65001)).allowed, true);
  const [ready] = await providerHealthSummary(db, ["groq"], { groq: fingerprint }, 65001);
  assert.equal(ready.status, "ready", "cooldown expiry permits a retry but does not prove provider recovery");
  assert.equal(ready.lastErrorClass, "rate_limit");
  await recordProviderSuccess(db, "groq", fingerprint, 123, 65002);
  const [summary] = await providerHealthSummary(db, ["groq"], { groq: fingerprint }, 65003);
  assert.equal(summary.status, "healthy");
  assert.equal(summary.lastErrorClass, null);
  assert.equal(summary.lastLatencyMs, 123);
});

test("provider diagnostics never expose config fingerprints or credentials", async () => {
  const db = memoryDb();
  const secret = "do-not-expose-this-key";
  const fingerprint = await providerConfigFingerprint("openrouter", "model", secret);
  await recordProviderFailure(db, "openrouter", fingerprint, new Error("OpenRouter HTTP 503"), 1000);
  const summary = await providerHealthSummary(db, ["openrouter"], { openrouter: fingerprint }, 1001);
  assert.equal(JSON.stringify(summary).includes(secret), false);
  assert.equal(JSON.stringify(summary).includes(fingerprint), false);
  assert.equal(summary[0].lastErrorClass, "transient");
});


test("provider diagnostics report unknown after a configuration fingerprint changes", async () => {
  const db = memoryDb();
  const oldFingerprint = await providerConfigFingerprint("groq", "old-model", "old-key");
  await recordProviderFailure(db, "groq", oldFingerprint, new Error("Groq HTTP 401"), 1000);
  const newFingerprint = await providerConfigFingerprint("groq", "new-model", "new-key");
  const [summary] = await providerHealthSummary(db, ["groq"], { groq: newFingerprint }, 1001);
  assert.equal(summary.status, "unknown");
  assert.equal(summary.lastErrorClass, null);
});


test("D1 cache misses still read isolate fallback after a failed health write", async () => {
  const db = {
    prepare(sql) {
      const statement = {
        bind() { return statement; },
        async first() { return null; },
        async run() { throw new Error("temporary D1 write failure"); },
      };
      return statement;
    },
  };
  const fingerprint = await providerConfigFingerprint("grok", "fallback-test-model", "fallback-test-key");
  await recordProviderFailure(db, "grok", fingerprint, new Error("Grok HTTP 401"), 10_000);
  assert.deepEqual(await providerCanAttempt(db, "grok", fingerprint, 10_001), {
    allowed: false, reason: "provider credentials or configuration need attention",
  });
});


test("isolate fallback wins over a stale readable D1 row after a failed write", async () => {
  const staleFingerprint = await providerConfigFingerprint("gemini", "stale-model", "stale-key");
  const fingerprint = await providerConfigFingerprint("gemini", "current-model", "current-key");
  const db = {
    prepare(sql) {
      const statement = {
        bind() { return statement; },
        async first() {
          if (!sql.startsWith("SELECT")) return null;
          return {
            config_fingerprint: staleFingerprint, status: "healthy", failure_count: 0,
            cooldown_until_ms: null, last_error_class: null,
            last_latency_ms: null, last_success_at_ms: null,
          };
        },
        async run() { throw new Error("temporary D1 write failure"); },
      };
      return statement;
    },
  };
  await recordProviderFailure(db, "gemini", fingerprint, new Error("Gemini HTTP 401: invalid key"), 20_000);
  assert.deepEqual(await providerCanAttempt(db, "gemini", fingerprint, 20_001), {
    allowed: false, reason: "provider credentials or configuration need attention",
  });
});


test("OpenAI provider health is isolated by model and credential fingerprint", async () => {
  const db = memoryDb();
  const secret = "test-openai-secret-never-log";
  const fingerprint = await providerConfigFingerprint("openai", "gpt-6.3-astra", secret);
  await recordProviderFailure(db, "openai", fingerprint, new Error("OpenAI HTTP 429: rate limit"), 20_000);
  assert.equal((await providerCanAttempt(db, "openai", fingerprint, 20_001)).allowed, false);
  const summary = await providerHealthSummary(db, ["openai"], { openai: fingerprint }, 20_002);
  assert.equal(summary[0].provider, "openai");
  assert.equal(summary[0].status, "cooldown");
  assert.equal(JSON.stringify(summary).includes(secret), false);
  await recordProviderSuccess(db, "openai", fingerprint, 145, 80_001);
  const recovered = await providerHealthSummary(db, ["openai"], { openai: fingerprint }, 80_002);
  assert.equal(recovered[0].status, "healthy");
  assert.equal(recovered[0].lastLatencyMs, 145);
});
