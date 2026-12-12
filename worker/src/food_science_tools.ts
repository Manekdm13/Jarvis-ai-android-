import { ToolRegistry, type JsonValue } from "./tool_registry.ts";

type FoodCalculationInput = { [key: string]: JsonValue };
type FoodCalculation = {
  operation: string;
  formula: string;
  value: number;
  unit: string;
  inputs: Record<string, number>;
};

function positiveFinite(input: FoodCalculationInput, key: string): number {
  const value = input[key];
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0 || value > 1e12) {
    throw new TypeError(key + " must be a finite number greater than 0 and no greater than 1e12.");
  }
  return value;
}

function exactKeys(input: FoodCalculationInput, keys: string[]): boolean {
  return Object.keys(input).length === keys.length && keys.every((key) => Object.hasOwn(input, key));
}

function calculateFoodMetric(input: FoodCalculationInput): FoodCalculation {
  const operation = typeof input.operation === "string" ? input.operation : "";
  if (operation === "mass_fraction_percent" && exactKeys(input, ["operation", "ingredientMass", "totalMass"])) {
    const ingredientMass = positiveFinite(input, "ingredientMass");
    const totalMass = positiveFinite(input, "totalMass");
    if (ingredientMass > totalMass) throw new TypeError("ingredientMass cannot exceed totalMass.");
    return {
      operation, formula: "(ingredientMass / totalMass) × 100",
      value: Number(((ingredientMass / totalMass) * 100).toFixed(6)), unit: "%",
      inputs: { ingredientMass, totalMass },
    };
  }
  if (operation === "process_yield_percent" && exactKeys(input, ["operation", "outputMass", "inputMass"])) {
    const outputMass = positiveFinite(input, "outputMass");
    const inputMass = positiveFinite(input, "inputMass");
    return {
      operation, formula: "(outputMass / inputMass) × 100",
      value: Number(((outputMass / inputMass) * 100).toFixed(6)), unit: "%",
      inputs: { outputMass, inputMass },
    };
  }
  if (operation === "dilution_final_volume" &&
      exactKeys(input, ["operation", "stockConcentration", "stockVolume", "targetConcentration"])) {
    const stockConcentration = positiveFinite(input, "stockConcentration");
    const stockVolume = positiveFinite(input, "stockVolume");
    const targetConcentration = positiveFinite(input, "targetConcentration");
    if (targetConcentration > stockConcentration) {
      throw new TypeError("targetConcentration cannot exceed stockConcentration for a dilution.");
    }
    return {
      operation, formula: "(stockConcentration × stockVolume) / targetConcentration",
      value: Number(((stockConcentration * stockVolume) / targetConcentration).toFixed(6)),
      unit: "same volume unit as stockVolume",
      inputs: { stockConcentration, stockVolume, targetConcentration },
    };
  }
  throw new TypeError("Unsupported food calculation operation or unexpected input fields.");
}

function validateFoodCalculationInput(value: unknown): value is FoodCalculationInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const input = value as FoodCalculationInput;
  try {
    calculateFoodMetric(input);
    return true;
  } catch {
    return false;
  }
}

/** Deterministic formulation/process arithmetic; never a food-safety or shelf-life decision. */
export function registerFoodScienceTools(registry: ToolRegistry): void {
  registry.register<FoodCalculationInput, FoodCalculation>({
    name: "food.calculate",
    version: "1.0.0",
    description: "Food Science calculator for ingredient mass fraction percentage, process yield percentage, and dilution final volume using C1V1=C2V2. Input is exactly one of: {operation:'mass_fraction_percent',ingredientMass:number,totalMass:number}; {operation:'process_yield_percent',outputMass:number,inputMass:number}; {operation:'dilution_final_volume',stockConcentration:number,stockVolume:number,targetConcentration:number}. Arithmetic only; not food-safety, shelf-life, or compliance validation.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: validateFoodCalculationInput,
    execute: async (input) => calculateFoodMetric(input),
  });
}
