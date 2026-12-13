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

export type ResearchOutput = { query: string; findings: WebSearchResult[]; sourceCount: number };

export type ResearchComparisonOutput = {
  comparisons: Array<{ dimension: string; findings: WebSearchResult[]; sourceCount: number }>;
};

function validateResearchComparisonInput(value: unknown): value is { dimensions: string[] } {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 1 && Array.isArray(record.dimensions) &&
    record.dimensions.length >= 2 && record.dimensions.length <= 4 &&
    record.dimensions.every((item) => typeof item === "string" && item.trim().length >= 2 && item.length <= 180) &&
    new Set(record.dimensions.map((item) => (item as string).trim().toLowerCase())).size === record.dimensions.length;
}

function trustedPublicResults(value: unknown): WebSearchResult[] {
  if (!value || typeof value !== "object" || !Array.isArray((value as WebSearchOutput).results)) {
    throw new Error("Research provider returned an invalid result payload.");
  }
  return (value as WebSearchOutput).results.filter((item) => {
    if (!item || typeof item.title !== "string" || typeof item.url !== "string" ||
        typeof item.snippet !== "string") return false;
    try {
      const url = new URL(item.url);
      return url.protocol === "https:" && url.hostname.includes(".") &&
        !url.username && !url.password && url.hostname !== "google.com" &&
        !url.hostname.endsWith(".google.com");
    } catch { return false; }
  }).slice(0, 8).map((item) => ({
    title: item.title.slice(0, 240), url: item.url.slice(0, 2048), snippet: item.snippet.slice(0, 600),
  }));
}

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
      description: "Read-only public web search. Input schema: { query: string }. Returns up to eight HTTPS source URLs and short snippets.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateWebSearchInput,
      execute: async ({ query }, context) => {
        const result = await webSearch(query.trim(), context.signal);
        return { query: query.trim(), results: trustedPublicResults(result) };
      },
    });

    registry.register<{ dimensions: string[] }, ResearchComparisonOutput>({
      name: "research.compare",
      version: "1.0.0",
      description: "Research Lab comparison specialist: independently search two to four public dimensions and return separate source-backed evidence groups. Input schema: { dimensions: string[] }.",
      requiredScopes: [],
      timeoutMs: 90_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateResearchComparisonInput,
      execute: async ({ dimensions }, context) => {
        const comparisons: ResearchComparisonOutput["comparisons"] = [];
        for (const dimension of dimensions) {
          const query = dimension.trim();
          const result = await webSearch(query, context.signal);
          const findings = trustedPublicResults(result);
          comparisons.push({ dimension: query, findings, sourceCount: findings.length });
        }
        return { comparisons };
      },
    });

    registry.register<{ query: string }, ResearchOutput>({
      name: "research.run",
      version: "1.0.0",
      description: "Research Lab specialist: investigate a public topic using read-only web search and return up to eight verified HTTPS source findings with snippets. Input schema: { query: string }.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateWebSearchInput,
      execute: async ({ query }, context) => {
        const result = await webSearch(query.trim(), context.signal);
        const findings = trustedPublicResults(result);
        return { query: query.trim(), findings, sourceCount: findings.length };
      },
    });
  }
}


/** Match only explicit calculator commands; ordinary chat stays on the model path. */
export function extractExplicitMathExpression(message: string): string | null {
  const match = /^(?:calculate|compute|solve)\s+(.+?)\s*[?]?$/i.exec(message.trim());
  if (!match) return null;
  const expression = match[1].trim();
  if (!expression || expression.length > 200) return null;
  // Natural-language food/science requests must reach the Brain tool selector,
  // not be misclassified as raw arithmetic expressions.
  if (!/^[0-9eE+\-*/().\s]+$/.test(expression)) return null;
  return expression;
}
