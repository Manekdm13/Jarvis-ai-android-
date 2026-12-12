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


test("Brain coordinates a bounded multi-tool mission sequentially and returns provenance for every specialist", async () => {
  const registry = new ToolRegistry();
  const order = [];
  registry.register({
    name: "research.lookup",
    version: "1.0.0",
    description: "Look up public research evidence.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object" && typeof input.query === "string",
    execute: async ({ query }) => {
      order.push("research");
      return { evidence: "Official source for " + query, source: "https://example.org/source", amount: 125 };
    },
  });
  registry.register({
    name: "math.calculate",
    version: "1.0.0",
    description: "Calculate a numeric estimate.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object" && typeof input.value === "number",
    execute: async ({ value }) => {
      order.push("math");
      return { estimate: value * 12 };
    },
  });
  const router = new BrainToolRouter(registry, ["research.lookup", "math.calculate"]);
  const result = await router.routeMission({
    steps: [
      { tool: "research.lookup", input: { query: "annual food safety cost" } },
      { tool: "math.calculate", input: { value: { "$ref": { step: 0, path: ["amount"] } } } },
    ],
  }, { grantedScopes: [], requestId: "mission-e2e-1" });

  assert.equal(result.routed, true);
  assert.equal(result.completed, true);
  assert.deepEqual(order, ["research", "math"]);
  assert.equal(result.results.length, 2);
  assert.deepEqual(result.results[0].result.data, {
    evidence: "Official source for annual food safety cost",
    source: "https://example.org/source",
    amount: 125,
  });
  assert.deepEqual(result.results[1].result.data, { estimate: 1500 });
  assert.equal(result.results[0].result.provenance.requestId, "mission-e2e-1:step-0");
  assert.equal(result.results[1].result.provenance.requestId, "mission-e2e-1:step-1");
});

test("Brain preflights every mission tool before executing any step", async () => {
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [
      { tool: "math.double", input: { value: 2 } },
      { tool: "device.message.send", input: { text: "not allowed" } },
    ],
  }, trusted);
  assert.equal(result.routed, false);
  assert.match(result.reason, /not enabled/);
  assert.equal(calls(), 0);
});

test("Brain halts a mission on the first failed step and preserves partial results", async () => {
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [
      { tool: "math.double", input: { value: "invalid" } },
      { tool: "math.double", input: { value: 2 } },
    ],
  }, trusted);
  assert.equal(result.routed, true);
  assert.equal(result.completed, false);
  assert.equal(result.results.length, 1);
  assert.equal(result.results[0].result.ok, false);
  assert.equal(calls(), 0);
});

test("Brain rejects oversized mission plans and extra model-controlled metadata", async () => {
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [{ tool: "math.double", input: { value: 1 } }],
    grantedScopes: ["math:calculate"],
    approved: true,
  }, { grantedScopes: [] });
  assert.equal(result.routed, false);
  assert.equal(calls(), 0);
  const tooMany = await router.routeMission({
    steps: Array.from({ length: 5 }, () => ({ tool: "math.double", input: { value: 1 } })),
  }, trusted);
  assert.equal(tooMany.routed, false);
  assert.equal(calls(), 0);
});
