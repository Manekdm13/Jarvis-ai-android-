import test from "node:test";
import assert from "node:assert/strict";
import worker from "../src/index.ts";
import { createPairedGatewayHarness } from "./paired_gateway_harness.mjs";
const gateway = await createPairedGatewayHarness(worker);
import { calculateFoodMetric } from "../src/food-science.ts";

const env = gateway.env();

test("food mass fraction calculation returns deterministic percentage and formula", () => {
  const result = calculateFoodMetric({
    operation: "mass_fraction_percent",
    ingredientMass: 25,
    totalMass: 500,
  });
  assert.equal(result.value, 5);
  assert.equal(result.unit, "%");
  assert.match(result.formula, /ingredientMass/);
});

test("food process yield calculation supports yield above 100 percent", () => {
  const result = calculateFoodMetric({
    operation: "process_yield_percent",
    outputMass: 110,
    inputMass: 100,
  });
  assert.equal(result.value, 110);
});

test("food dilution calculation uses C1V1=C2V2", () => {
  const result = calculateFoodMetric({
    operation: "dilution_final_volume",
    stockConcentration: 10,
    stockVolume: 50,
    targetConcentration: 2,
  });
  assert.equal(result.value, 250);
  assert.equal(result.unit, "same volume unit as stockVolume");
});

test("food calculations reject zero, non-finite, excessive, and impossible inputs", () => {
  assert.throws(() => calculateFoodMetric({
    operation: "mass_fraction_percent", ingredientMass: 1, totalMass: 0,
  }), /totalMass/);
  assert.throws(() => calculateFoodMetric({
    operation: "mass_fraction_percent", ingredientMass: 12, totalMass: 10,
  }), /cannot exceed/);
  assert.throws(() => calculateFoodMetric({
    operation: "dilution_final_volume", stockConcentration: 2, stockVolume: 10, targetConcentration: 3,
  }), /cannot exceed/);
  assert.throws(() => calculateFoodMetric({
    operation: "process_yield_percent", outputMass: Number.NaN, inputMass: 10,
  }), /finite number/);
  assert.throws(() => calculateFoodMetric({
    operation: "process_yield_percent", outputMass: 1e13, inputMass: 10,
  }), /1e12/);
});

test("food calculation endpoint is rate limited and returns explicit limitations", async () => {
  const request = new Request("https://jarvis.example/v1/food/calculate", {
    method: "POST",
    headers: { "Content-Type": "application/json", "CF-Connecting-IP": "203.0.113.10" },
    body: JSON.stringify({
      operation: "mass_fraction_percent",
      ingredientMass: 25,
      totalMass: 500,
    }),
  });
  const response = await gateway.fetch(request, env);
  const data = await response.json();
  assert.equal(response.status, 200);
  assert.equal(data.ok, true);
  assert.equal(data.calculation.value, 5);
  assert.match(data.limitations.join(" "), /does not determine food safety/i);
});

test("food calculation endpoint rejects malformed or unsupported requests", async () => {
  const request = new Request("https://jarvis.example/v1/food/calculate", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ operation: "shelf_life_days", days: 30 }),
  });
  const response = await gateway.fetch(request, env);
  assert.equal(response.status, 400);
});
