import { ToolRegistry, type JsonValue } from "./tool_registry.ts";
import { calculateFoodMetric, type FoodCalculation } from "./food-science.ts";

type FoodInput = { [key: string]: JsonValue };

const REQUIRED_KEYS: Record<string, string[]> = {
  mass_fraction_percent: ["operation", "ingredientMass", "totalMass"],
  process_yield_percent: ["operation", "outputMass", "inputMass"],
  dilution_final_volume: ["operation", "stockConcentration", "stockVolume", "targetConcentration"],
  moisture_content_wet_basis: ["operation", "wetMass", "dryMass"],
  moisture_content_dry_basis: ["operation", "wetMass", "dryMass"],
  total_solids_percent: ["operation", "dryMass", "sampleMass"],
  batch_scale_ingredient_mass: ["operation", "ingredientMass", "currentBatchMass", "targetBatchMass"],
};

function validateFoodInput(value: unknown): value is FoodInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const input = value as FoodInput;
  const operation = input.operation;
  if (typeof operation !== "string" || !Object.hasOwn(REQUIRED_KEYS, operation)) return false;
  const keys = REQUIRED_KEYS[operation];
  if (Object.keys(input).length !== keys.length || !keys.every((key) => Object.hasOwn(input, key))) return false;
  try {
    calculateFoodMetric(input);
    return true;
  } catch {
    return false;
  }
}

/** Register deterministic formulation arithmetic; never infer food safety or shelf life. */
export function registerFoodScienceTools(registry: ToolRegistry): void {
  registry.register<FoodInput, FoodCalculation>({
    name: "food.calculate",
    version: "1.0.0",
    description: "Calculate ingredient mass fraction percentage, process yield percentage, or dilution final volume using C1V1=C2V2. Arithmetic only; not food-safety, shelf-life, or regulatory-compliance validation.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: validateFoodInput,
    execute: async (input) => calculateFoodMetric(input),
    verify: (input, output) => {
      const expected = calculateFoodMetric(input);
      return output.operation === expected.operation &&
        output.formula === expected.formula &&
        output.value === expected.value &&
        output.unit === expected.unit &&
        JSON.stringify(output.inputs) === JSON.stringify(expected.inputs);
    },
  });
}
