export type ToolRisk = "read_only";
export type ToolInput = Record<string, unknown>;

export interface RegisteredTool {
  name: string;
  description: string;
  risk: ToolRisk;
  idempotent: true;
  inputSchema: {
    type: "object";
    required: string[];
    additionalProperties: false;
    properties: Record<string, { type: "string" | "number"; description: string; maxLength?: number }>;
  };
}

const UNITS: Record<string, { dimension: string; factor: number; offset?: number }> = {
  m: { dimension: "length", factor: 1 }, km: { dimension: "length", factor: 1000 },
  cm: { dimension: "length", factor: 0.01 }, mm: { dimension: "length", factor: 0.001 },
  mi: { dimension: "length", factor: 1609.344 }, ft: { dimension: "length", factor: 0.3048 },
  in: { dimension: "length", factor: 0.0254 },
  kg: { dimension: "mass", factor: 1 }, g: { dimension: "mass", factor: 0.001 },
  mg: { dimension: "mass", factor: 0.000001 }, lb: { dimension: "mass", factor: 0.45359237 },
  oz: { dimension: "mass", factor: 0.028349523125 },
  l: { dimension: "volume", factor: 1 }, ml: { dimension: "volume", factor: 0.001 },
  gal: { dimension: "volume", factor: 3.785411784 },
  s: { dimension: "time", factor: 1 }, min: { dimension: "time", factor: 60 },
  h: { dimension: "time", factor: 3600 },
  c: { dimension: "temperature", factor: 1 },
  f: { dimension: "temperature", factor: 5 / 9, offset: -32 * 5 / 9 },
  k: { dimension: "temperature", factor: 1, offset: -273.15 },
};

export const TOOL_REGISTRY: readonly RegisteredTool[] = [
  {
    name: "calculator.evaluate",
    description: "Evaluate a bounded arithmetic expression. Supports +, -, *, /, %, ^ and parentheses.",
    risk: "read_only",
    idempotent: true,
    inputSchema: { type: "object", required: ["expression"], additionalProperties: false,
      properties: { expression: { type: "string", maxLength: 120, description: "Arithmetic expression; no variables, functions, or code." } } },
  },
  {
    name: "units.convert",
    description: "Convert between supported length, mass, volume, time, and temperature units.",
    risk: "read_only",
    idempotent: true,
    inputSchema: { type: "object", required: ["value", "from", "to"], additionalProperties: false,
      properties: {
        value: { type: "number", description: "Finite numeric value." },
        from: { type: "string", maxLength: 8, description: "Source unit symbol." },
        to: { type: "string", maxLength: 8, description: "Target unit symbol." },
      } },
  },
] as const;

function tokenize(expression: string): string[] {
  if (expression.length < 1 || expression.length > 120 || !/^[0-9+*/%().\s^-]+$/.test(expression)) {
    throw new Error("Expression contains unsupported characters or exceeds 120 characters.");
  }
  const tokens = expression.match(/(?:\d+(?:\.\d*)?|\.\d+)|[()+\-*/%^]/g) ?? [];
  if (tokens.join("").replace(/\s/g, "") !== expression.replace(/\s/g, "")) {
    throw new Error("Expression contains an invalid token.");
  }
  if (tokens.length > 64) throw new Error("Expression exceeds the 64-token limit.");
  return tokens;
}

function evaluateArithmetic(expression: string): number {
  const tokens = tokenize(expression);
  const values: number[] = [];
  const operators: string[] = [];
  const precedence: Record<string, number> = { "+": 1, "-": 1, "*": 2, "/": 2, "%": 2, "u+": 3, "u-": 3, "^": 4 };
  const rightAssociative = new Set(["^", "u+", "u-"]);
  let expectValue = true;
  const apply = () => {
    const op = operators.pop();
    if (!op) throw new Error("Invalid expression.");
    if (op === "u+" || op === "u-") {
      if (values.length < 1) throw new Error("Missing operand.");
      const value = values.pop()!;
      values.push(op === "u-" ? -value : value);
      return;
    }
    if (values.length < 2) throw new Error("Missing operand.");
    const b = values.pop()!;
    const a = values.pop()!;
    if ((op === "/" || op === "%") && b === 0) throw new Error("Division by zero is not allowed.");
    const result = op === "+" ? a + b : op === "-" ? a - b : op === "*" ? a * b :
      op === "/" ? a / b : op === "%" ? a % b : Math.pow(a, b);
    if (!Number.isFinite(result)) throw new Error("Calculation result is outside the finite numeric range.");
    values.push(result);
  };
  for (const token of tokens) {
    if (/^(?:\d+(?:\.\d*)?|\.\d+)$/.test(token)) {
      if (!expectValue) throw new Error("Missing operator.");
      const value = Number(token);
      if (!Number.isFinite(value)) throw new Error("Invalid number.");
      values.push(value);
      expectValue = false;
    } else if (token === "(") {
      if (!expectValue) throw new Error("Missing operator before parenthesis.");
      operators.push(token);
    } else if (token === ")") {
      if (expectValue) throw new Error("Missing value before closing parenthesis.");
      while (operators.length && operators[operators.length - 1] !== "(") apply();
      if (operators.pop() !== "(") throw new Error("Mismatched parentheses.");
      expectValue = false;
    } else {
      let op = token;
      if (expectValue) {
        if (op !== "+" && op !== "-") throw new Error("Expected a number or unary sign.");
        op = op === "+" ? "u+" : "u-";
      }
      // A prefix sign belongs to the operand that follows it. Do not reduce
      // a pending exponent before that operand exists (for example, 2^-2).
      if (op !== "u+" && op !== "u-") {
        while (operators.length && operators[operators.length - 1] !== "(" &&
          (precedence[operators[operators.length - 1]] > precedence[op] ||
            (precedence[operators[operators.length - 1]] === precedence[op] && !rightAssociative.has(op)))) apply();
      }
      operators.push(op);
      expectValue = true;
    }
  }
  if (expectValue) throw new Error("Expression ends with an operator.");
  while (operators.length) {
    if (operators[operators.length - 1] === "(") throw new Error("Mismatched parentheses.");
    apply();
  }
  if (values.length !== 1 || !Number.isFinite(values[0])) throw new Error("Expression is invalid or out of range.");
  return values[0];
}

function convert(value: number, from: string, to: string): number {
  const source = UNITS[from.toLowerCase()];
  const target = UNITS[to.toLowerCase()];
  if (!source || !target) throw new Error("Unsupported unit. Use a unit listed in the tool description.");
  if (source.dimension !== target.dimension) throw new Error("Source and target units must have the same dimension.");
  if (!Number.isFinite(value) || Math.abs(value) > 1e15) throw new Error("Value must be finite and within the supported range.");
  const base = value * source.factor + (source.offset ?? 0);
  const result = (base - (target.offset ?? 0)) / target.factor;
  if (!Number.isFinite(result)) throw new Error("Converted value is outside the finite numeric range.");
  return Number(result.toPrecision(12));
}

export function executeRegisteredTool(name: string, input: unknown): { output: Record<string, unknown>; risk: ToolRisk } {
  if (!input || typeof input !== "object" || Array.isArray(input)) throw new Error("Tool input must be a JSON object.");
  const args = input as ToolInput;
  if (name === "calculator.evaluate") {
    if (Object.keys(args).length !== 1 || typeof args.expression !== "string") throw new Error("calculator.evaluate requires only a string expression.");
    return { output: { expression: args.expression, value: evaluateArithmetic(args.expression) }, risk: "read_only" };
  }
  if (name === "units.convert") {
    if (Object.keys(args).length !== 3 || typeof args.value !== "number" ||
        typeof args.from !== "string" || typeof args.to !== "string") {
      throw new Error("units.convert requires exactly value, from, and to fields.");
    }
    return { output: { input: args.value, from: args.from, to: args.to, value: convert(args.value, args.from, args.to) }, risk: "read_only" };
  }
  throw new Error("Unknown or unavailable tool.");
}
