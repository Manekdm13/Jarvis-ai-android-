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
  assert.equal(tool.hasPostconditionVerifier, true);
  assert.match(tool.description, /not food-safety, shelf-life, or regulatory-compliance validation/i);
});


test("food.calculate executes wet-basis and dry-basis moisture calculations", async () => {
  const tools = registry();
  const wet = await tools.execute("food.calculate", {
    operation: "moisture_content_wet_basis", wetMass: 100, dryMass: 25,
  }, { grantedScopes: [] });
  const dry = await tools.execute("food.calculate", {
    operation: "moisture_content_dry_basis", wetMass: 100, dryMass: 25,
  }, { grantedScopes: [] });
  assert.equal(wet.ok, true);
  if (wet.ok) {
    assert.equal(wet.data.value, 75);
    assert.equal(wet.data.unit, "% wet basis");
  }
  assert.equal(dry.ok, true);
  if (dry.ok) {
    assert.equal(dry.data.value, 300);
    assert.equal(dry.data.unit, "% dry basis");
  }
});

test("food.calculate executes total-solids and batch-scale calculations", async () => {
  const tools = registry();
  const solids = await tools.execute("food.calculate", {
    operation: "total_solids_percent", dryMass: 18, sampleMass: 60,
  }, { grantedScopes: [] });
  const scale = await tools.execute("food.calculate", {
    operation: "batch_scale_ingredient_mass",
    ingredientMass: 12, currentBatchMass: 80, targetBatchMass: 250,
  }, { grantedScopes: [] });
  assert.equal(solids.ok, true);
  if (solids.ok) assert.equal(solids.data.value, 30);
  assert.equal(scale.ok, true);
  if (scale.ok) assert.equal(scale.data.value, 37.5);
});

test("food.calculate rejects impossible moisture and solids inputs", async () => {
  const tools = registry();
  for (const input of [
    { operation: "moisture_content_wet_basis", wetMass: 20, dryMass: 25 },
    { operation: "moisture_content_dry_basis", wetMass: 20, dryMass: 25 },
    { operation: "total_solids_percent", dryMass: 80, sampleMass: 60 },
    { operation: "batch_scale_ingredient_mass", ingredientMass: 10, currentBatchMass: 0, targetBatchMass: 20 },
  ]) {
    const result = await tools.execute("food.calculate", input, { grantedScopes: [] });
    assert.equal(result.ok, false);
  }
});
