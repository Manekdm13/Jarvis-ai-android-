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


  if (operation === "moisture_content_wet_basis") {
    const wetMass = positiveFinite(input, "wetMass");
    const dryMass = positiveFinite(input, "dryMass");
    if (dryMass > wetMass) throw new TypeError("dryMass cannot exceed wetMass.");
    return {
      operation,
      formula: "((wetMass - dryMass) / wetMass) × 100",
      value: Number((((wetMass - dryMass) / wetMass) * 100).toFixed(6)),
      unit: "% wet basis",
      inputs: { wetMass, dryMass },
    };
  }

  if (operation === "moisture_content_dry_basis") {
    const wetMass = positiveFinite(input, "wetMass");
    const dryMass = positiveFinite(input, "dryMass");
    if (dryMass > wetMass) throw new TypeError("dryMass cannot exceed wetMass.");
    return {
      operation,
      formula: "((wetMass - dryMass) / dryMass) × 100",
      value: Number((((wetMass - dryMass) / dryMass) * 100).toFixed(6)),
      unit: "% dry basis",
      inputs: { wetMass, dryMass },
    };
  }

  if (operation === "total_solids_percent") {
    const dryMass = positiveFinite(input, "dryMass");
    const sampleMass = positiveFinite(input, "sampleMass");
    if (dryMass > sampleMass) throw new TypeError("dryMass cannot exceed sampleMass.");
    return {
      operation,
      formula: "(dryMass / sampleMass) × 100",
      value: Number(((dryMass / sampleMass) * 100).toFixed(6)),
      unit: "% total solids",
      inputs: { dryMass, sampleMass },
    };
  }

  if (operation === "batch_scale_ingredient_mass") {
    const ingredientMass = positiveFinite(input, "ingredientMass");
    const currentBatchMass = positiveFinite(input, "currentBatchMass");
    const targetBatchMass = positiveFinite(input, "targetBatchMass");
    return {
      operation,
      formula: "(ingredientMass / currentBatchMass) × targetBatchMass",
      value: Number(((ingredientMass / currentBatchMass) * targetBatchMass).toFixed(6)),
      unit: "same mass unit as ingredientMass",
      inputs: { ingredientMass, currentBatchMass, targetBatchMass },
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
