/**
 * Narrow boundary between model-proposed tool calls and trusted tool execution.
 *
 * Model output is always untrusted: it can select only a server-allowlisted
 * registered tool and provide its input. It cannot grant scopes, register code,
 * choose retry policy, or supply trusted request/idempotency metadata.
 */
import type { ExecuteToolOptions, ToolRegistry, ToolResult } from "./tool_registry.ts";

export type TrustedBrainToolContext = {
  grantedScopes: Iterable<string>;
  requestId?: string;
  idempotencyKey?: string;
};

export type BrainToolRouteResult =
  | { routed: false; reason: string }
  | { routed: true; tool: string; result: ToolResult };

export type BrainMissionStepResult = {
  index: number;
  tool: string;
  result: ToolResult;
};

export type BrainMissionRouteResult =
  | { routed: false; reason: string }
  | { routed: true; completed: boolean; results: BrainMissionStepResult[] };

type ModelToolProposal = { tool: string; input: unknown };
type ModelMissionProposal = { steps: ModelToolProposal[] };

function parseJsonObject(value: unknown, maxLength = 12_000): Record<string, unknown> | null {
  let candidate = value;
  if (typeof candidate === "string") {
    if (candidate.length > maxLength) return null;
    try { candidate = JSON.parse(candidate); } catch { return null; }
  }
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) return null;
  return candidate as Record<string, unknown>;
}

function parseProposal(value: unknown): ModelToolProposal | null {
  const record = parseJsonObject(value, 8_000);
  if (!record || typeof record.tool !== "string" ||
      !/^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*){1,3}$/.test(record.tool) ||
      !Object.hasOwn(record, "input")) return null;
  return { tool: record.tool, input: record.input };
}

function parseMissionProposal(value: unknown): ModelMissionProposal | null {
  const record = parseJsonObject(value);
  if (!record) return null;
  // Keep single-tool proposals compatible while moving Brain to mission plans.
  if (!Object.hasOwn(record, "steps")) {
    const single = parseProposal(record);
    return single ? { steps: [single] } : null;
  }
  if (!Array.isArray(record.steps) || record.steps.length < 1 || record.steps.length > 4 ||
      Object.keys(record).some((key) => key !== "steps")) return null;
  const steps: ModelToolProposal[] = [];
  for (const raw of record.steps) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return null;
    const step = raw as Record<string, unknown>;
    if (Object.keys(step).some((key) => key !== "tool" && key !== "input") ||
        typeof step.tool !== "string" ||
        !/^[a-z][a-z0-9]*(?:\.[a-z][a-z0-9]*){1,3}$/.test(step.tool) ||
        !Object.hasOwn(step, "input")) return null;
    steps.push({ tool: step.tool, input: step.input });
  }
  return { steps };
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
    const result = await this.registry.execute(proposal.tool, proposal.input, this.executionOptions(trustedContext));
    return { routed: true, tool: proposal.tool, result };
  }

  /**
   * Execute a bounded, sequential multi-specialist plan. The complete plan is
   * preflighted before the first side effect; only server context grants scopes
   * and replay metadata. A failed step halts the mission and preserves prior
   * results for honest partial-progress reporting.
   */
  async routeMission(
    modelProposal: unknown,
    trustedContext: TrustedBrainToolContext,
  ): Promise<BrainMissionRouteResult> {
    const mission = parseMissionProposal(modelProposal);
    if (!mission) return { routed: false, reason: "Model mission plan is malformed or exceeds the four-step limit." };

    for (const step of mission.steps) {
      if (!this.allowedTools.has(step.tool)) {
        return { routed: false, reason: "Mission contains a tool that is not enabled for Brain routing: " + step.tool };
      }
    }

    const results: BrainMissionStepResult[] = [];
    for (let index = 0; index < mission.steps.length; index += 1) {
      const step = mission.steps[index];
      const base = this.executionOptions(trustedContext);
      const options: ExecuteToolOptions = {
        ...base,
        ...(base.requestId ? { requestId: (base.requestId + ":step-" + index).slice(0, 96) } : {}),
        ...(base.idempotencyKey ? { idempotencyKey: (base.idempotencyKey + ":step-" + index).slice(0, 128) } : {}),
      };
      const result = await this.registry.execute(step.tool, step.input, options);
      results.push({ index, tool: step.tool, result });
      if (!result.ok) return { routed: true, completed: false, results };
    }
    return { routed: true, completed: true, results };
  }

  private executionOptions(context: TrustedBrainToolContext): ExecuteToolOptions {
    return {
      grantedScopes: context.grantedScopes,
      ...(context.requestId ? { requestId: context.requestId } : {}),
      ...(context.idempotencyKey ? { idempotencyKey: context.idempotencyKey } : {}),
    };
  }
}
