import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { registerFoodScienceTools } from "../src/food_science_tools.ts";

function registry() {
  const value = new ToolRegistry();
  registerFoodScienceTools(value);
  return value;
}

test("food.calculate executes mass fraction with provenance", async () => {
  const result = await registry().execute("food.calculate", {
    operation: "mass_fraction_percent", ingredientMass: 25, totalMass: 500,
  }, { grantedScopes: [], requestId: "food-mass-1" });
  assert.equal(result.ok, true);
  if (result.ok) {
    assert.equal(result.data.value, 5);
    assert.equal(result.data.unit, "%");
    assert.equal(result.provenance.tool, "food.calculate");
    assert.equal(result.provenance.requestId, "food-mass-1");
  }
});

test("food.calculate executes process yield and dilution", async () => {
  const tools = registry();
  const yieldResult = await tools.execute("food.calculate", {
    operation: "process_yield_percent", outputMass: 110, inputMass: 100,
  }, { grantedScopes: [] });
  const dilution = await tools.execute("food.calculate", {
    operation: "dilution_final_volume", stockConcentration: 10, stockVolume: 50, targetConcentration: 2,
  }, { grantedScopes: [] });
  assert.equal(yieldResult.ok, true);
  if (yieldResult.ok) assert.equal(yieldResult.data.value, 110);
  assert.equal(dilution.ok, true);
  if (dilution.ok) assert.equal(dilution.data.value, 250);
});

test("food.calculate rejects impossible values, non-finite values, and unexpected fields", async () => {
  const tools = registry();
  for (const input of [
    { operation: "mass_fraction_percent", ingredientMass: 12, totalMass: 10 },
    { operation: "mass_fraction_percent", ingredientMass: 1, totalMass: 0 },
    { operation: "process_yield_percent", outputMass: Number.NaN, inputMass: 10 },
    { operation: "process_yield_percent", outputMass: 1e13, inputMass: 10 },
    { operation: "dilution_final_volume", stockConcentration: 2, stockVolume: 10, targetConcentration: 3 },
    { operation: "mass_fraction_percent", ingredientMass: 1, totalMass: 10, admin: true },
  ]) {
    const result = await tools.execute("food.calculate", input, { grantedScopes: [] });
    assert.equal(result.ok, false);
  }
});

test("food.calculate catalog declares arithmetic-only limits", () => {
  const tool = registry().list().find((item) => item.name === "food.calculate");
  assert.ok(tool);
  assert.match(tool.description, /not food-safety, shelf-life, or regulatory-compliance validation/i);
});
