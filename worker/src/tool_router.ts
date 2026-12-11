/**
 * Narrow boundary between model-proposed tool calls and trusted tool execution.
 *
 * Model output is always untrusted: it can select only a server-allowlisted
 * registered tool and provide its input. It cannot grant scopes, register code,
 * choose retry policy, or supply trusted request/idempotency metadata.
 */
import type { ExecuteToolOptions, JsonValue, ToolRegistry, ToolResult } from "./tool_registry.ts";

export type TrustedBrainToolContext = {
  grantedScopes: Iterable<string>;
  requestId?: string;
  idempotencyKey?: string;
};

export type BrainToolRouteResult =
  | { routed: false; reason: string }
  | { routed: true; tool: string; result: ToolResult };

type ModelToolProposal = { tool: string; input: unknown };

function parseProposal(value: unknown): ModelToolProposal | null {
  let candidate = value;
  if (typeof candidate === "string") {
    if (candidate.length > 8_000) return null;
    try { candidate = JSON.parse(candidate); } catch { return null; }
  }
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) return null;
  const record = candidate as Record<string, unknown>;
  if (typeof record.tool !== "string" ||
      !/^[a-z][a-z0-9]*(?:\\.[a-z][a-z0-9]*){1,3}$/.test(record.tool) ||
      !Object.hasOwn(record, "input")) return null;
  return { tool: record.tool, input: record.input };
}

export class BrainToolRouter {
  private readonly registry: ToolRegistry;
  private readonly allowedTools: ReadonlySet<string>;

  constructor(registry: ToolRegistry, serverAllowedTools: Iterable<string>) {
    this.registry = registry;
    this.allowedTools = new Set(serverAllowedTools);
  }

  async route(
    modelProposal: unknown,
    trustedContext: TrustedBrainToolContext,
  ): Promise<BrainToolRouteResult> {
    const proposal = parseProposal(modelProposal);
    if (!proposal) return { routed: false, reason: "Model tool proposal is malformed." };
    if (!this.allowedTools.has(proposal.tool)) {
      return { routed: false, reason: "Tool is not enabled for Brain routing." };
    }

    // Only trusted application context supplies authorization and replay metadata.
    const options: ExecuteToolOptions = {
      grantedScopes: trustedContext.grantedScopes,
      ...(trustedContext.requestId ? { requestId: trustedContext.requestId } : {}),
      ...(trustedContext.idempotencyKey ? { idempotencyKey: trustedContext.idempotencyKey } : {}),
    };
    const result = await this.registry.execute(proposal.tool, proposal.input, options);
    return { routed: true, tool: proposal.tool, result };
  }
}

export type BrainToolProposalPayload = JsonValue;
