import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry, ToolExecutionError } from "../src/tool_registry.ts";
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

test("mission cancellation aborts the active specialist and prevents later steps", async () => {
  const controller = new AbortController();
  const registry = new ToolRegistry();
  let downstreamCalls = 0;
  registry.register({
    name: "task.active",
    version: "1.0.0",
    description: "A cancellable active specialist.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async (_input, { signal }) => {
      controller.abort();
      if (signal.aborted) throw new Error("active specialist observed cancellation");
      return { completed: true };
    },
  });
  registry.register({
    name: "task.downstream",
    version: "1.0.0",
    description: "Must not run after mission cancellation.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => { downstreamCalls += 1; return { completed: true }; },
  });
  const router = new BrainToolRouter(registry, ["task.active", "task.downstream"]);
  const result = await router.routeMission({
    steps: [
      { tool: "task.active", input: {} },
      { tool: "task.downstream", input: {} },
    ],
  }, { grantedScopes: [], requestId: "cancel-mission-1", signal: controller.signal });

  assert.equal(result.routed, true);
  assert.equal(result.completed, false);
  assert.equal(result.results.length, 1);
  assert.equal(result.results[0].result.ok, false);
  assert.match(result.results[0].result.error, /cancelled/i);
  assert.equal(downstreamCalls, 0);
});

test("an already-cancelled mission never invokes its first specialist", async () => {
  const controller = new AbortController();
  controller.abort();
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [{ tool: "math.double", input: { value: 21 } }],
  }, { grantedScopes: ["math:calculate"], signal: controller.signal });
  assert.equal(result.routed, true);
  assert.equal(result.completed, false);
  assert.equal(result.results[0].result.ok, false);
  assert.match(result.results[0].result.error, /cancelled/i);
  assert.equal(calls(), 0);
});

test("mission output verifier rejects an unfulfilled specialist postcondition and halts downstream tools", async () => {
  const registry = new ToolRegistry();
  let downstreamCalls = 0;
  registry.register({
    name: "task.commit",
    version: "1.0.0",
    description: "A specialist that must prove its commit result.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => ({ committed: false, receipt: null }),
    verify: (_input, output) => output.committed === true && typeof output.receipt === "string",
  });
  registry.register({
    name: "task.followup",
    version: "1.0.0",
    description: "Must not run after failed verification.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => { downstreamCalls += 1; return { completed: true }; },
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const mission = await router.routeMission({
    steps: [
      { tool: "task.commit", input: {} },
      { tool: "task.followup", input: {} },
    ],
  }, { grantedScopes: [], requestId: "verified-postcondition-1" });

  assert.equal(mission.routed, true);
  assert.equal(mission.completed, false);
  assert.equal(mission.results.length, 1);
  assert.equal(mission.results[0].result.ok, false);
  assert.match(mission.results[0].result.error, /failed verification/i);
  assert.equal(downstreamCalls, 0);
});

test("mission output verifier exceptions fail closed rather than accepting tool output", async () => {
  const registry = new ToolRegistry();
  registry.register({
    name: "task.inspect",
    version: "1.0.0",
    description: "A specialist with a failing verifier.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => ({ inspected: true }),
    verify: () => { throw new Error("verifier crashed"); },
  });
  const result = await registry.execute("task.inspect", {}, { grantedScopes: [] });
  assert.equal(result.ok, false);
  assert.match(result.error, /failed verification/i);
});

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

test("Brain preflights all eight mission steps before executing the first tool", async () => {
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [
      ...Array.from({ length: 7 }, () => ({ tool: "math.double", input: { value: 2 } })),
      { tool: "device.message.send", input: { text: "not allowed" } },
    ],
  }, trusted);
  assert.equal(result.routed, false);
  assert.match(result.reason, /not enabled/);
  assert.equal(calls(), 0);
});

test("Brain rejects invalid first-step input during preflight without invoking tools", async () => {
  const { router, calls } = setup();
  const result = await router.routeMission({
    steps: [
      { tool: "math.double", input: { value: "invalid" } },
      { tool: "math.double", input: { value: 2 } },
    ],
  }, trusted);
  assert.equal(result.routed, false);
  assert.match(result.reason, /step 1 failed preflight.*schema validation/i);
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
    steps: Array.from({ length: 9 }, () => ({ tool: "math.double", input: { value: 1 } })),
  }, trusted);
  assert.equal(tooMany.routed, false);
  assert.equal(calls(), 0);
});

test("Brain executes an eight-step dependency chain with verified provenance", async () => {
  const { router } = setup();
  const steps = Array.from({ length: 8 }, (_, index) => ({
    tool: "math.double",
    input: index === 0
      ? { value: 1 }
      : { value: { "$ref": { step: index - 1, path: ["result"] } } },
  }));
  const result = await router.routeMission({ steps }, trusted);
  assert.equal(result.routed, true);
  assert.equal(result.completed, true);
  assert.equal(result.results.length, 8);
  assert.equal(result.results[7].result.data.result, 256);
  assert.deepEqual(
    result.results.map((item) => item.result.provenance.requestId),
    Array.from({ length: 8 }, (_, index) => "brain-req-1:step-" + index),
  );
});


import { registerCoreTools } from "../src/core_tools.ts";
import { registerFoodScienceTools } from "../src/food_science_tools.ts";

test("Brain completes an eight-step real Math-to-Food specialist dependency chain", async () => {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  registerFoodScienceTools(registry);
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const steps = [
    { tool: "math.calculate", input: { expression: "12.5 * 2" } },
    ...Array.from({ length: 7 }, (_, index) => ({
      tool: "food.calculate",
      input: {
        operation: "mass_fraction_percent",
        ingredientMass: { "$ref": { step: index === 0 ? 0 : index, path: [index === 0 ? "result" : "value"] } },
        totalMass: 500,
      },
    })),
  ];
  const mission = await router.routeMission({ steps }, {
    grantedScopes: [],
    requestId: "eight-step-real-specialists",
  });
  assert.equal(mission.routed, true);
  assert.equal(mission.completed, true);
  assert.equal(mission.results.length, 8);
  assert.deepEqual(
    mission.results.map((step) => step.tool),
    ["math.calculate", ...Array(7).fill("food.calculate")],
  );
  assert.equal(mission.results[0].result.data.result, 25);
  assert.equal(mission.results[1].result.data.value, 5);
  assert.ok(Math.abs(mission.results[7].result.data.value - 0.00032) < 1e-12);
  assert.deepEqual(
    mission.results.map((step) => step.result.provenance.requestId),
    Array.from({ length: 8 }, (_, index) => "eight-step-real-specialists:step-" + index),
  );
});

test("real registered Math and Food Science specialists hand off validated output in one Brain mission", async () => {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  registerFoodScienceTools(registry);
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));

  const mission = await router.routeMission({
    steps: [
      { tool: "math.calculate", input: { expression: "12.5 * 2" } },
      {
        tool: "food.calculate",
        input: {
          operation: "mass_fraction_percent",
          ingredientMass: { "$ref": { step: 0, path: ["result"] } },
          totalMass: 500,
        },
      },
    ],
  }, { grantedScopes: [], requestId: "cross-specialist-acceptance" });

  assert.equal(mission.routed, true);
  assert.equal(mission.completed, true);
  assert.deepEqual(mission.results.map((step) => step.tool), ["math.calculate", "food.calculate"]);
  assert.deepEqual(mission.results[0].result.data, { expression: "12.5 * 2", result: 25 });
  assert.equal(mission.results[1].result.data.value, 5);
  assert.equal(mission.results[1].result.data.unit, "%");
  assert.equal(mission.results[0].result.provenance.requestId, "cross-specialist-acceptance:step-0");
  assert.equal(mission.results[1].result.provenance.requestId, "cross-specialist-acceptance:step-1");
});

test("cross-specialist mission stops after a downstream validation failure and retains verified partial output", async () => {
  const registry = new ToolRegistry();
  registerCoreTools(registry);
  registerFoodScienceTools(registry);
  let laterToolCalls = 0;
  registry.register({
    name: "audit.record",
    version: "1.0.0",
    description: "Test-only downstream marker.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => { laterToolCalls += 1; return { recorded: true }; },
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));

  const mission = await router.routeMission({
    steps: [
      { tool: "math.calculate", input: { expression: "8 * 4" } },
      {
        tool: "food.calculate",
        input: {
          operation: "mass_fraction_percent",
          ingredientMass: { "$ref": { step: 0, path: ["result"] } },
          totalMass: 10,
        },
      },
      { tool: "audit.record", input: { marker: true } },
    ],
  }, { grantedScopes: [], requestId: "partial-progress-acceptance" });

  assert.equal(mission.routed, true);
  assert.equal(mission.completed, false);
  assert.equal(mission.results.length, 2);
  assert.equal(mission.results[0].result.ok, true);
  assert.equal(mission.results[0].result.data.result, 32);
  assert.equal(mission.results[1].result.ok, false);
  assert.match(mission.results[1].result.error, /schema validation/);
  assert.equal(laterToolCalls, 0);
});

test("cross-specialist output references reject missing paths without invoking the consumer", async () => {
  const registry = new ToolRegistry();
  let consumerCalls = 0;
  registry.register({
    name: "source.lookup",
    version: "1.0.0",
    description: "Returns a bounded object.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: () => true,
    execute: async () => ({ available: 17 }),
  });
  registry.register({
    name: "consumer.accept",
    version: "1.0.0",
    description: "Counts consumer invocations.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: () => true,
    execute: async () => { consumerCalls += 1; return { accepted: true }; },
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const mission = await router.routeMission({
    steps: [
      { tool: "source.lookup", input: {} },
      { tool: "consumer.accept", input: { value: { "$ref": { step: 0, path: ["missing"] } } } },
    ],
  }, { grantedScopes: [], requestId: "invalid-handoff-acceptance" });

  assert.equal(mission.routed, true);
  assert.equal(mission.completed, false);
  assert.equal(mission.results.length, 2);
  assert.equal(mission.results[0].result.ok, true);
  assert.equal(mission.results[1].result.ok, false);
  assert.match(mission.results[1].result.error, /path was not present/);
  assert.equal(consumerCalls, 0);
});


test("Brain preflights downstream schemas before an earlier side effect can run", async () => {
  let sideEffects = 0;
  const registry = new ToolRegistry();
  registry.register({
    name: "audit.write",
    version: "1.0.0",
    description: "Test side effect that must not run if a later step is invalid.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: false,
    validate: (input) => input && typeof input === "object",
    execute: async () => { sideEffects += 1; return { written: true }; },
  });
  registry.register({
    name: "math.double",
    version: "1.0.0",
    description: "Double a finite number.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: numberInput,
    execute: async ({ value }) => ({ result: value * 2 }),
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.routeMission({
    steps: [
      { tool: "audit.write", input: { record: "first" } },
      { tool: "math.double", input: { value: "not-a-number" } },
    ],
  }, { grantedScopes: [], requestId: "preflight-schema-1" });
  assert.equal(result.routed, false);
  assert.match(result.reason, /step 2 failed preflight.*schema validation/i);
  assert.equal(sideEffects, 0);
});

test("Brain preflights every downstream permission before executing the mission", async () => {
  let sideEffects = 0;
  const registry = new ToolRegistry();
  registry.register({
    name: "audit.write",
    version: "1.0.0",
    description: "Test side effect that must not run if a later permission is missing.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: false,
    validate: (input) => input && typeof input === "object",
    execute: async () => { sideEffects += 1; return { written: true }; },
  });
  registry.register({
    name: "device.change",
    version: "1.0.0",
    description: "Permission-gated device change fixture.",
    requiredScopes: ["device:write"],
    timeoutMs: 500,
    idempotent: false,
    validate: (input) => input && typeof input === "object",
    execute: async () => ({ changed: true }),
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.routeMission({
    steps: [
      { tool: "audit.write", input: { record: "first" } },
      { tool: "device.change", input: { setting: "example" } },
    ],
  }, { grantedScopes: [], requestId: "preflight-scope-1" });
  assert.equal(result.routed, false);
  assert.match(result.reason, /step 2 failed preflight.*authorization denied/i);
  assert.equal(sideEffects, 0);
});

test("Brain rejects allowlisted names that are absent from the trusted registry before execution", async () => {
  const { registry, calls } = setup();
  const router = new BrainToolRouter(registry, ["math.double", "ghost.execute"]);
  const result = await router.routeMission({
    steps: [
      { tool: "math.double", input: { value: 2 } },
      { tool: "ghost.execute", input: {} },
    ],
  }, trusted);
  assert.equal(result.routed, false);
  assert.match(result.reason, /step 2 failed preflight.*not registered/i);
  assert.equal(calls(), 0);
});


test("Brain preserves trusted permission scopes across every step when supplied as a one-shot iterable", async () => {
  const registry = new ToolRegistry();
  const executions = [];
  registry.register({
    name: "math.double",
    version: "1.0.0",
    description: "Double a finite number.",
    requiredScopes: ["math:calculate"],
    timeoutMs: 500,
    idempotent: true,
    validate: numberInput,
    execute: async ({ value }) => { executions.push(value); return { result: value * 2 }; },
  });
  const router = new BrainToolRouter(registry, ["math.double"]);
  function* grantedOnce() { yield "math:calculate"; }
  const result = await router.routeMission({
    steps: [
      { tool: "math.double", input: { value: 2 } },
      { tool: "math.double", input: { value: 3 } },
    ],
  }, { grantedScopes: grantedOnce(), requestId: "one-shot-scope-iterable" });
  assert.equal(result.routed, true);
  assert.equal(result.completed, true);
  assert.deepEqual(executions, [2, 3]);
});


test("mission recovers from a retryable specialist failure and safely hands verified output to the next specialist", async () => {
  const registry = new ToolRegistry();
  let attempts = 0;
  const order = [];
  registry.register({
    name: "internet.lookup",
    version: "1.0.0",
    description: "Fetch a source-backed numeric fact with bounded retry.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 2,
    retryDelayMs: 0,
    validate: (input) => input && typeof input === "object" && typeof input.query === "string",
    execute: async ({ query }) => {
      attempts += 1;
      order.push("lookup-" + attempts);
      if (attempts === 1) throw new ToolExecutionError("Temporary provider failure", true);
      return { query, amount: 12, source: "https://example.org/report" };
    },
    verify: (input, output) => output.query === input.query &&
      Number.isFinite(output.amount) && output.amount > 0 &&
      output.source === "https://example.org/report",
  });
  registry.register({
    name: "math.total",
    version: "1.0.0",
    description: "Calculate a total from the verified lookup result.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object" &&
      typeof input.amount === "number" && Number.isFinite(input.amount),
    execute: async ({ amount }) => {
      order.push("math");
      return { total: amount * 5 };
    },
    verify: (input, output) => output.total === input.amount * 5,
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const mission = await router.routeMission({
    steps: [
      { tool: "internet.lookup", input: { query: "verified market statistic" } },
      { tool: "math.total", input: { amount: { "$ref": { step: 0, path: ["amount"] } } } },
    ],
  }, { grantedScopes: [], requestId: "retry-recovery-chain" });

  assert.equal(mission.routed, true);
  assert.equal(mission.completed, true);
  assert.equal(attempts, 2);
  assert.deepEqual(order, ["lookup-1", "lookup-2", "math"]);
  assert.equal(mission.results[0].result.provenance.attempts, 2);
  assert.deepEqual(mission.results[1].result.data, { total: 60 });
});

test("idempotent replay re-verifies cached specialist output and rejects corrupted cached data", async () => {
  let stored = null;
  let executions = 0;
  const store = {
    async get() { return stored; },
    async put(_key, value) { stored = value; },
  };
  const registry = new ToolRegistry(store);
  registry.register({
    name: "task.receipt",
    version: "1.0.0",
    description: "Produce a verified receipt.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input && typeof input === "object",
    execute: async () => { executions += 1; return { receipt: "valid" }; },
    verify: (_input, output) => output.receipt === "valid",
  });

  const first = await registry.execute("task.receipt", {}, {
    grantedScopes: [], idempotencyKey: "receipt-replay-check",
  });
  assert.equal(first.ok, true);
  assert.equal(first.provenance.idempotency, "stored");
  stored.result = { receipt: "tampered" };

  const replay = await registry.execute("task.receipt", {}, {
    grantedScopes: [], idempotencyKey: "receipt-replay-check",
  });
  assert.equal(replay.ok, false);
  assert.match(replay.error, /cached tool output failed verification/i);
  assert.equal(executions, 1);
});


test("cancellation during idempotency lookup cannot return a cached success", async () => {
  const controller = new AbortController();
  let executions = 0;
  const store = {
    async get() {
      await new Promise((resolve) => setTimeout(resolve, 0));
      controller.abort();
      return { inputFingerprint: "{}", result: { receipt: "cached" } };
    },
    async put() {},
  };
  const registry = new ToolRegistry(store);
  registry.register({
    name: "task.cached",
    version: "1.0.0",
    description: "A cached operation that must honor mission cancellation.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input !== null && typeof input === "object" && !Array.isArray(input),
    execute: async () => { executions += 1; return { receipt: "fresh" }; },
    verify: (_input, output) => typeof output.receipt === "string",
  });
  const result = await registry.execute("task.cached", {}, {
    grantedScopes: [], idempotencyKey: "cancel-during-cache-read", signal: controller.signal,
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /cancelled/i);
  assert.equal(executions, 0);
});

test("cancellation while persisting a verified result cannot be reported as mission success", async () => {
  const controller = new AbortController();
  const store = {
    async get() { return null; },
    async put() {
      await new Promise((resolve) => setTimeout(resolve, 0));
      controller.abort();
    },
  };
  const registry = new ToolRegistry(store);
  registry.register({
    name: "task.persist",
    version: "1.0.0",
    description: "A verified operation with cancellable result persistence.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    validate: (input) => input !== null && typeof input === "object" && !Array.isArray(input),
    execute: async () => ({ committed: true }),
    verify: (_input, output) => output.committed === true,
  });
  const result = await registry.execute("task.persist", {}, {
    grantedScopes: [], idempotencyKey: "cancel-during-cache-write", signal: controller.signal,
  });
  assert.equal(result.ok, false);
  assert.match(result.error, /cancelled/i);
});
