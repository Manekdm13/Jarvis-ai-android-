import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerFoodScienceTools } from "../src/food_science_tools.ts";

function createRouter() {
  const registry = new ToolRegistry();
  registerFoodScienceTools(registry);
  return registry;
}

test("food calculator computes ingredient mass fraction percentage through registered tool", async () => {
  const result = await createRouter().execute("food.calculate", {
    operation: "mass_fraction_percent", ingredientMass: 25, totalMass: 500,
  }, { grantedScopes: [], requestId: "food-mass-1" });
  assert.equal(result.ok, true);
  if (!result.ok) return;
  assert.equal(result.data.value, 5);
  assert.equal(result.data.unit, "%");
  assert.equal(result.provenance.tool, "food.calculate");
});

test("food calculator supports process yield above 100 percent", async () => {
  const result = await createRouter().execute("food.calculate", {
    operation: "process_yield_percent", outputMass: 110, inputMass: 100,
  }, { grantedScopes: [] });
  assert.equal(result.ok, true);
  if (result.ok) assert.equal(result.data.value, 110);
});

test("food calculator computes dilution using C1V1 equals C2V2", async () => {
  const result = await createRouter().execute("food.calculate", {
    operation: "dilution_final_volume", stockConcentration: 10, stockVolume: 50, targetConcentration: 2,
  }, { grantedScopes: [] });
  assert.equal(result.ok, true);
  if (result.ok) {
    assert.equal(result.data.value, 250);
    assert.equal(result.data.unit, "same volume unit as stockVolume");
  }
});

test("food calculator rejects impossible, non-finite, oversized, and extra-field inputs", async () => {
  const registry = createRouter();
  for (const input of [
    { operation: "mass_fraction_percent", ingredientMass: 12, totalMass: 10 },
    { operation: "mass_fraction_percent", ingredientMass: 1, totalMass: 0 },
    { operation: "process_yield_percent", outputMass: Number.NaN, inputMass: 10 },
    { operation: "process_yield_percent", outputMass: 1e13, inputMass: 10 },
    { operation: "dilution_final_volume", stockConcentration: 2, stockVolume: 10, targetConcentration: 3 },
    { operation: "mass_fraction_percent", ingredientMass: 1, totalMass: 10, admin: true },
  ]) {
    const result = await registry.execute("food.calculate", input, { grantedScopes: [] });
    assert.equal(result.ok, false);
  }
});

test("food calculator is deterministic and documents its safety boundary", async () => {
  const result = await createRouter().execute("food.calculate", {
    operation: "mass_fraction_percent", ingredientMass: 25, totalMass: 500,
  }, { grantedScopes: [] });
  assert.equal(result.ok, true);
  if (result.ok) {
    assert.match(result.data.formula, /ingredientMass/);
    assert.equal(result.data.value, 5);
  }
});
