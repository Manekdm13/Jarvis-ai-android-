/**
 * First deterministic, low-risk tool registered for Brain routing.
 * This calculator parses arithmetic directly; it never evaluates source code.
 */
import { ToolRegistry } from "./tool_registry.ts";

type MathInput = { expression: string };
type MathOutput = { expression: string; result: number };

function validateMathInput(value: unknown): value is MathInput {
  return Boolean(value && typeof value === "object" && !Array.isArray(value) &&
    typeof (value as Record<string, unknown>).expression === "string" &&
    ((value as Record<string, unknown>).expression as string).length <= 200);
}

class ArithmeticParser {
  private readonly source: string;
  private offset = 0;
  private tokens = 0;

  constructor(source: string) {
    this.source = source;
  }

  parse(): number {
    const result = this.expression();
    this.skipWhitespace();
    if (this.offset !== this.source.length) throw new Error("Unexpected character in expression.");
    if (!Number.isFinite(result)) throw new Error("Result is outside the finite number range.");
    return result;
  }

  private skipWhitespace(): void {
    while (/\s/.test(this.source[this.offset] || "") && this.offset < this.source.length) this.offset += 1;
  }

  private countToken(): void {
    this.tokens += 1;
    if (this.tokens > 100) throw new Error("Expression is too complex.");
  }

  private consume(character: string): boolean {
    this.skipWhitespace();
    if (this.source[this.offset] !== character) return false;
    this.offset += 1;
    this.countToken();
    return true;
  }

  private expression(): number {
    let value = this.term();
    while (true) {
      if (this.consume("+")) value += this.term();
      else if (this.consume("-")) value -= this.term();
      else return value;
    }
  }

  private term(): number {
    let value = this.factor();
    while (true) {
      if (this.consume("*")) value *= this.factor();
      else if (this.consume("/")) {
        const divisor = this.factor();
        if (divisor === 0) throw new Error("Division by zero is not allowed.");
        value /= divisor;
      } else return value;
    }
  }

  private factor(): number {
    this.skipWhitespace();
    if (this.consume("+")) return this.factor();
    if (this.consume("-")) return -this.factor();
    if (this.consume("(")) {
      const value = this.expression();
      if (!this.consume(")")) throw new Error("Missing closing parenthesis.");
      return value;
    }
    const remaining = this.source.slice(this.offset);
    const match = /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?/.exec(remaining);
    if (!match) throw new Error("Expected a number.");
    this.offset += match[0].length;
    this.countToken();
    const value = Number(match[0]);
    if (!Number.isFinite(value)) throw new Error("Number is outside the finite range.");
    return value;
  }
}

export type WebSearchResult = { title: string; url: string; snippet: string };
export type WebSearchOutput = { query: string; results: WebSearchResult[] };
export type WebSearchHandler = (query: string, signal: AbortSignal) => Promise<WebSearchOutput>;

function validateWebSearchInput(value: unknown): value is { query: string } {
  return Boolean(value && typeof value === "object" && !Array.isArray(value) &&
    typeof (value as Record<string, unknown>).query === "string" &&
    ((value as Record<string, unknown>).query as string).trim().length >= 2 &&
    ((value as Record<string, unknown>).query as string).length <= 300 &&
    Object.keys(value as Record<string, unknown>).every((key) => key === "query"));
}

export function registerCoreTools(registry: ToolRegistry, webSearch?: WebSearchHandler): void {
  registry.register<MathInput, MathOutput>({
    name: "math.calculate",
    version: "1.0.0",
    description: "Safely evaluate basic arithmetic expressions.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: validateMathInput,
    execute: async ({ expression }) => ({
      expression,
      result: new ArithmeticParser(expression).parse(),
    }),
  });

  if (webSearch) {
    registry.register<{ query: string }, WebSearchOutput>({
      name: "web.search",
      version: "1.0.0",
      description: "Search public web pages and return source URLs with short snippets. Read-only.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateWebSearchInput,
      execute: async ({ query }, context) => {
        const result = await webSearch(query.trim(), context.signal);
        if (!result || !Array.isArray(result.results)) {
          throw new Error("Web search returned an invalid result payload.");
        }
        const results = result.results.slice(0, 8).filter((item) =>
          item && typeof item.title === "string" && typeof item.url === "string" &&
          /^https:\/\//i.test(item.url) && typeof item.snippet === "string"
        );
        return { query: query.trim(), results };
      },
    });
  }
}


/** Match only explicit calculator commands; ordinary chat stays on the model path. */
export function extractExplicitMathExpression(message: string): string | null {
  const match = /^(?:calculate|compute|solve)\s+(.+?)\s*[?]?$/i.exec(message.trim());
  if (!match) return null;
  const expression = match[1].trim();
  return expression.length > 0 && expression.length <= 200 ? expression : null;
}
