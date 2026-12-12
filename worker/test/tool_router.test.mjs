import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

const numberInput = (value) => value && typeof value === "object" &&
  !Array.isArray(value) && typeof value.value === "number" && Number.isFinite(value.value);

function setup() {
  let calls = 0;
  const registry = new ToolRegistry();
  registry.register({
    name: "math.double",
    version: "1.0.0",
    description: "Double a finite number.",
    requiredScopes: ["math:calculate"],
    timeoutMs: 500,
    idempotent: true,
    validate: numberInput,
    execute: async ({ value }) => { calls += 1; return { result: value * 2 }; },
  });
  return { registry, router: new BrainToolRouter(registry, ["math.double"]), calls: () => calls };
}

const trusted = { grantedScopes: ["math:calculate"], requestId: "brain-req-1" };

test("routes a valid model proposal only to a server-allowlisted registered tool", async () => {
  const { router, calls } = setup();
  const result = await router.route(JSON.stringify({ tool: "math.double", input: { value: 21 } }), trusted);
  assert.equal(result.routed, true);
  assert.equal(result.tool, "math.double");
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data, { result: 42 });
  assert.equal(result.result.provenance.requestId, "brain-req-1");
  assert.equal(calls(), 1);
});

test("rejects malformed model output without executing a handler", async () => {
  const { router, calls } = setup();
  for (const proposal of ["not json", "{}", null, { tool: "Math.double", input: { value: 1 } }]) {
    const result = await router.route(proposal, trusted);
    assert.equal(result.routed, false);
  }
  assert.equal(calls(), 0);
});

test("model cannot select an unapproved or unregistered tool", async () => {
  const { router, calls } = setup();
  const result = await router.route({ tool: "system.shell", input: { command: "id" } }, trusted);
  assert.deepEqual(result, { routed: false, reason: "Tool is not enabled for Brain routing." });
  assert.equal(calls(), 0);
});

test("trusted permission context remains authoritative over model arguments", async () => {
  const { router, calls } = setup();
  const result = await router.route({
    tool: "math.double",
    input: { value: 5 },
    grantedScopes: ["math:calculate"],
    approved: true,
  }, { grantedScopes: [] });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /authorization denied/);
  assert.equal(calls(), 0);
});

test("input validation is enforced by the registry after routing", async () => {
  const { router, calls } = setup();
  const result = await router.route({ tool: "math.double", input: { value: "5" } }, trusted);
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /schema validation/);
  assert.equal(calls(), 0);
});

test("untrusted model output cannot override trusted request metadata", async () => {
  const { router } = setup();
  const result = await router.route({
    tool: "math.double",
    input: { value: 3 },
    requestId: "attacker-controlled",
    idempotencyKey: "attacker-controlled",
  }, trusted);
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.provenance.requestId, "brain-req-1");
  assert.equal(result.result.provenance.idempotency, "not-requested");
});
