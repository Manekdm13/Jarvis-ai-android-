import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import { registerFoodScienceTools } from "../src/food_science_tools.ts";

function buildSpecialistRouter(order, webSearch) {
  const registry = new ToolRegistry();
  registerCoreTools(registry, webSearch);
  registerFoodScienceTools(registry);
  const execute = registry.execute.bind(registry);
  registry.execute = async (name, input, options) => {
    order.push(name);
    return execute(name, input, options);
  };
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

test("Brain executes a real Research → capability evaluation → Food Science specialist mission", async () => {
  const order = [];
  let observedQuery = "";
  const controller = new AbortController();
  const router = buildSpecialistRouter(order, async (query, signal) => {
    observedQuery = query;
    assert.equal(signal instanceof AbortSignal, true);
    assert.equal(signal.aborted, false);
    return {
      query,
      results: [{
        title: "Food formulation reference",
        url: "https://foodsafety.example.org/formulation",
        snippet: "Reference material for food formulation calculations.",
      }],
    };
  });

  const result = await router.routeMission({
    steps: [
      {
        tool: "research.run",
        input: { query: "food formulation mass fraction reference" },
      },
      {
        tool: "capabilities.assess",
        input: { goal: { "$ref": { step: 0, path: ["query"] } } },
      },
      {
        tool: "food.calculate",
        input: {
          operation: "mass_fraction_percent",
          ingredientMass: 12,
          totalMass: 80,
        },
      },
    ],
  }, { grantedScopes: [], requestId: "three-specialist-proof-1", signal: controller.signal });

  assert.equal(result.routed, true);
  assert.equal(result.completed, true, JSON.stringify(result));
  assert.equal(observedQuery, "food formulation mass fraction reference");
  assert.deepEqual(order, ["research.run", "capabilities.assess", "food.calculate"]);
  assert.deepEqual(result.results.map((step) => step.tool), order);
  assert.equal(result.results.every((step) => step.result.ok), true);

  const research = result.results[0].result.data;
  assert.equal(research.sourceCount, 1);
  assert.equal(research.findings[0].url, "https://foodsafety.example.org/formulation");

  const assessment = result.results[1].result.data;
  assert.equal(assessment.goal, observedQuery);
  assert.ok(assessment.availableTools.length > 0 && assessment.availableTools.length <= 8);
  assert.ok(assessment.availableTools.some((tool) => tool.name === "food.calculate"));

  const calculation = result.results[2].result.data;
  assert.equal(calculation.operation, "mass_fraction_percent");
  assert.equal(calculation.value, 15);
  assert.equal(calculation.unit, "%");

  assert.deepEqual(result.results.map((step) => step.result.provenance.requestId), [
    "three-specialist-proof-1:step-0",
    "three-specialist-proof-1:step-1",
    "three-specialist-proof-1:step-2",
  ]);
});

test("specialist mission preflights a protected later action before research can run", async () => {
  let researchCalls = 0;
  const registry = new ToolRegistry();
  registerCoreTools(registry, async (query) => {
    researchCalls += 1;
    return { query, results: [] };
  });
  registerFoodScienceTools(registry);
  registry.register({
    name: "account.update",
    version: "1.0.0",
    description: "A protected account action used to verify fail-closed preflight.",
    requiredScopes: ["account:write", "owner:approval"],
    timeoutMs: 500,
    idempotent: false,
    validate: (input) => input !== null && typeof input === "object" && !Array.isArray(input),
    execute: async () => ({ changed: true }),
  });
  const protectedRouter = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));

  const result = await protectedRouter.routeMission({
    steps: [
      { tool: "research.run", input: { query: "safe public research" } },
      { tool: "account.update", input: { setting: "email" } },
    ],
  }, { grantedScopes: [], requestId: "three-specialist-proof-denied" });

  assert.equal(result.routed, false);
  assert.match(result.reason, /authorization denied/i);
  assert.equal(researchCalls, 0);
});

test("failed upstream specialist stops the mission and never invokes downstream specialists", async () => {
  const order = [];
  const router = buildSpecialistRouter(order, async () => {
    throw new Error("trusted research adapter unavailable");
  });

  const result = await router.routeMission({
    steps: [
      { tool: "research.run", input: { query: "food formulation reference" } },
      {
        tool: "capabilities.assess",
        input: { goal: { "$ref": { step: 0, path: ["query"] } } },
      },
      {
        tool: "food.calculate",
        input: {
          operation: "mass_fraction_percent",
          ingredientMass: 12,
          totalMass: 80,
        },
      },
    ],
  }, { grantedScopes: [], requestId: "three-specialist-proof-failure" });

  assert.equal(result.routed, true);
  assert.equal(result.completed, false);
  assert.equal(result.results.length, 1);
  assert.equal(result.results[0].tool, "research.run");
  assert.equal(result.results[0].result.ok, false);
  assert.deepEqual(order, ["research.run"]);
});
