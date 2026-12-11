import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";
import { executeRegisteredTool, TOOL_REGISTRY } from "../src/tool-registry.ts";

const token = "j".repeat(64);
const limiter = { limit: async () => ({ success: true }) };
const env = (extra = {}) => ({ JARVIS_APP_TOKEN: token, CHAT_LIMITER: limiter, ...extra });
const auth = { Authorization: "Bearer " + token, "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.8" };

test("registry exposes only typed, explicitly read-only tools", () => {
  assert.deepEqual(TOOL_REGISTRY.map(item => item.name), ["calculator.evaluate", "units.convert"]);
  assert.ok(TOOL_REGISTRY.every(item => item.risk === "read_only" && item.idempotent));
  assert.ok(TOOL_REGISTRY.every(item => item.inputSchema.additionalProperties === false));
});

test("calculator evaluates arithmetic with precedence, parentheses, unary signs and exponentiation", () => {
  assert.equal(executeRegisteredTool("calculator.evaluate", { expression: "2 + 3 * (4 - 1)" }).output.value, 11);
  assert.equal(executeRegisteredTool("calculator.evaluate", { expression: "-2^2" }).output.value, -4);
  assert.equal(executeRegisteredTool("calculator.evaluate", { expression: "2^-2" }).output.value, 0.25);
  assert.equal(executeRegisteredTool("calculator.evaluate", { expression: "2^3^2" }).output.value, 512);
});

test("calculator rejects code, malformed expressions, division by zero and extra fields", () => {
  for (const expression of ["process.exit()", "1/0", "2 +", "1e6", "1;2"]) {
    assert.throws(() => executeRegisteredTool("calculator.evaluate", { expression }));
  }
  assert.throws(() => executeRegisteredTool("calculator.evaluate", { expression: "1+1", command: "whoami" }), /only a string expression/);
});

test("unit conversion handles length, mass, volume, time and temperature", () => {
  assert.equal(executeRegisteredTool("units.convert", { value: 1, from: "km", to: "m" }).output.value, 1000);
  assert.equal(executeRegisteredTool("units.convert", { value: 1000, from: "g", to: "kg" }).output.value, 1);
  assert.equal(executeRegisteredTool("units.convert", { value: 1, from: "l", to: "ml" }).output.value, 1000);
  assert.equal(executeRegisteredTool("units.convert", { value: 2, from: "h", to: "min" }).output.value, 120);
  assert.equal(executeRegisteredTool("units.convert", { value: 32, from: "f", to: "c" }).output.value, 0);
});

test("unit conversion rejects cross-dimension, unknown and non-finite inputs", () => {
  assert.throws(() => executeRegisteredTool("units.convert", { value: 1, from: "kg", to: "m" }), /same dimension/);
  assert.throws(() => executeRegisteredTool("units.convert", { value: 1, from: "stone", to: "kg" }), /Unsupported unit/);
  assert.throws(() => executeRegisteredTool("units.convert", { value: Infinity, from: "kg", to: "g" }), /finite/);
  assert.throws(() => executeRegisteredTool("units.convert", { value: 1, from: "kg", to: "g", extra: true }));
});

test("tool catalog and execution require app authorization", async () => {
  const denied = await worker.fetch(new Request("https://jarvis.example/v1/tools/catalog"), env());
  assert.equal(denied.status, 401);
  const catalog = await worker.fetch(new Request("https://jarvis.example/v1/tools/catalog", { headers: auth }), env());
  assert.equal(catalog.status, 200);
  assert.equal((await catalog.json()).tools.length, 2);
});

test("tool execution returns result provenance and rejects malformed request identifiers", async () => {
  const res = await worker.fetch(new Request("https://jarvis.example/v1/tools/execute", {
    method: "POST", headers: auth,
    body: JSON.stringify({ name: "calculator.evaluate", input: { expression: "6*7" }, requestId: "req-00000001" }),
  }), env());
  const data = await res.json();
  assert.equal(res.status, 200);
  assert.equal(data.output.value, 42);
  assert.equal(data.idempotent, true);
  assert.equal(data.provenance.requestId, "req-00000001");
  assert.equal(data.provenance.source, "jarvis-worker-local-tool");

  const invalid = await worker.fetch(new Request("https://jarvis.example/v1/tools/execute", {
    method: "POST", headers: auth,
    body: JSON.stringify({ name: "calculator.evaluate", input: { expression: "6*7" }, requestId: "x" }),
  }), env());
  assert.equal(invalid.status, 400);
});

test("tool execution enforces the rate limiter and bounded request size", async () => {
  const limited = await worker.fetch(new Request("https://jarvis.example/v1/tools/catalog", { headers: auth }), env({
    CHAT_LIMITER: { limit: async () => ({ success: false }) },
  }));
  assert.equal(limited.status, 429);
  const large = await worker.fetch(new Request("https://jarvis.example/v1/tools/execute", {
    method: "POST", headers: auth, body: JSON.stringify({ name: "calculator.evaluate", input: { expression: "1" }, requestId: "request-0001", padding: "x".repeat(5000) }),
  }), env());
  assert.equal(large.status, 413);
});
