export type FoodCalculationInput = Record<string, unknown>;

export type FoodCalculation = {
  operation: string;
  formula: string;
  value: number;
  unit: string;
  inputs: Record<string, number>;
};

function positiveFinite(input: Record<string, unknown>, key: string): number {
  const value = input[key];
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0 || value > 1e12) {
    throw new TypeError(key + " must be a finite number greater than 0 and no greater than 1e12.");
  }
  return value;
}

/**
 * Deterministic arithmetic for common food formulation/process calculations.
 * This does not establish food safety, regulatory compliance, or shelf life.
 */
export function calculateFoodMetric(input: FoodCalculationInput): FoodCalculation {
  const operation = typeof input.operation === "string" ? input.operation : "";

  if (operation === "mass_fraction_percent") {
    const ingredientMass = positiveFinite(input, "ingredientMass");
    const totalMass = positiveFinite(input, "totalMass");
    if (ingredientMass > totalMass) {
      throw new TypeError("ingredientMass cannot exceed totalMass.");
    }
    return {
      operation,
      formula: "(ingredientMass / totalMass) × 100",
      value: Number(((ingredientMass / totalMass) * 100).toFixed(6)),
      unit: "%",
      inputs: { ingredientMass, totalMass },
    };
  }

  if (operation === "process_yield_percent") {
    const outputMass = positiveFinite(input, "outputMass");
    const inputMass = positiveFinite(input, "inputMass");
    return {
      operation,
      formula: "(outputMass / inputMass) × 100",
      value: Number(((outputMass / inputMass) * 100).toFixed(6)),
      unit: "%",
      inputs: { outputMass, inputMass },
    };
  }

  if (operation === "dilution_final_volume") {
    const stockConcentration = positiveFinite(input, "stockConcentration");
    const stockVolume = positiveFinite(input, "stockVolume");
    const targetConcentration = positiveFinite(input, "targetConcentration");
    if (targetConcentration > stockConcentration) {
      throw new TypeError("targetConcentration cannot exceed stockConcentration for a dilution.");
    }
    return {
      operation,
      formula: "(stockConcentration × stockVolume) / targetConcentration",
      value: Number(((stockConcentration * stockVolume) / targetConcentration).toFixed(6)),
      unit: "same volume unit as stockVolume",
      inputs: { stockConcentration, stockVolume, targetConcentration },
    };
  }

  throw new TypeError("Unsupported food calculation operation.");
}
