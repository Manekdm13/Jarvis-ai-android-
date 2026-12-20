/**
 * Narrow boundary between model-proposed tool calls and trusted tool execution.
 *
 * Model output is always untrusted: it can select only a server-allowlisted
 * registered tool and provide its input. It cannot grant scopes, register code,
 * choose retry policy, or supply trusted request/idempotency metadata.
 */
import type { ExecuteToolOptions, OwnerActionApproval, ToolRegistry, ToolResult } from "./tool_registry.ts";

export type TrustedBrainToolContext = {
  grantedScopes: Iterable<string>;
  requestId?: string;
  idempotencyKey?: string;
  signal?: AbortSignal;
  /** Trusted server-verified approval; never sourced from model proposal JSON. */
  ownerApproval?: OwnerActionApproval;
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
  if (!record || Object.keys(record).some((key) => key !== "tool" && key !== "input") ||
      typeof record.tool !== "string" ||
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

function containsResultReference(value: unknown): boolean {
  if (Array.isArray(value)) return value.some(containsResultReference);
  if (!value || typeof value !== "object") return false;
  const record = value as Record<string, unknown>;
  if (Object.hasOwn(record, "$ref")) return true;
  return Object.values(record).some(containsResultReference);
}

function resolveMissionInput(
  value: unknown,
  previous: BrainMissionStepResult[],
  currentIndex: number,
): unknown {
  if (Array.isArray(value)) return value.map((item) => resolveMissionInput(item, previous, currentIndex));
  if (!value || typeof value !== "object") return value;
  const record = value as Record<string, unknown>;
  if (Object.hasOwn(record, "$ref")) {
    if (Object.keys(record).length !== 1) throw new Error("Mission result references cannot include extra fields.");
    const reference = record.$ref;
    if (!reference || typeof reference !== "object" || Array.isArray(reference)) {
      throw new Error("Mission result reference is malformed.");
    }
    const ref = reference as Record<string, unknown>;
    if (Object.keys(ref).some((key) => key !== "step" && key !== "path") ||
        !Number.isInteger(ref.step) || Number(ref.step) < 0 || Number(ref.step) >= currentIndex ||
        !Array.isArray(ref.path) || ref.path.length < 1 || ref.path.length > 6 ||
        !ref.path.every((part) => typeof part === "string" && /^[A-Za-z0-9_-]{1,64}$/.test(part))) {
      throw new Error("Mission result reference must point to a prior step and a bounded data path.");
    }
    const source = previous[Number(ref.step)]?.result;
    if (!source?.ok) throw new Error("Mission result reference points to an unsuccessful step.");
    let resolved: unknown = source.data;
    for (const part of ref.path as string[]) {
      if (!resolved || typeof resolved !== "object" || Array.isArray(resolved) ||
          !Object.hasOwn(resolved, part)) {
        throw new Error("Mission result reference path was not present in the prior tool output.");
      }
      resolved = (resolved as Record<string, unknown>)[part];
    }
    if (resolved === undefined) throw new Error("Mission result reference resolved to no value.");
    return resolved;
  }
  return Object.fromEntries(Object.entries(record).map(([key, item]) =>
    [key, resolveMissionInput(item, previous, currentIndex)]));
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

    // Preflight the entire plan before executing any step. This prevents a
    // valid early tool from producing side effects when a later step is
    // statically invalid or requires a permission the caller does not hold.
    const trustedOptions = this.executionOptions(trustedContext);
    for (let index = 0; index < mission.steps.length; index += 1) {
      const step = mission.steps[index];
      if (!this.allowedTools.has(step.tool)) {
        return { routed: false, reason: "Mission contains a tool that is not enabled for Brain routing: " + step.tool };
      }
      const check = this.registry.preflight(
        step.tool,
        step.input,
        trustedOptions,
        containsResultReference(step.input),
      );
      if (!check.ok) {
        return {
          routed: false,
          reason: "Mission step " + (index + 1) + " failed preflight: " + check.error,
        };
      }
    }

    const results: BrainMissionStepResult[] = [];
    for (let index = 0; index < mission.steps.length; index += 1) {
      const step = mission.steps[index];
      // Reuse the one-time trusted scope snapshot created before preflight.
      // Re-reading a one-shot iterable here would yield no grants after preflight.
      const base = trustedOptions;
      let resolvedInput: unknown;
      try {
        resolvedInput = resolveMissionInput(step.input, results, index);
      } catch (error) {
        const message = error instanceof Error ? error.message : "Mission input resolution failed.";
        return {
          routed: true,
          completed: false,
          results: [...results, {
            index,
            tool: step.tool,
            result: {
              ok: false,
              error: message,
              provenance: {
                tool: step.tool,
                version: "unknown",
                requestId: base.requestId || "mission",
                source: "jarvis-mission-orchestrator",
                startedAt: new Date().toISOString(),
                completedAt: new Date().toISOString(),
                attempts: 0,
                idempotency: "not-requested",
              },
            },
          }],
        };
      }
      const options: ExecuteToolOptions = {
        ...base,
        ...(base.requestId ? { requestId: (base.requestId + ":step-" + index).slice(0, 96) } : {}),
        ...(base.idempotencyKey ? { idempotencyKey: (base.idempotencyKey + ":step-" + index).slice(0, 128) } : {}),
      };
      const result = await this.registry.execute(step.tool, resolvedInput, options);
      results.push({ index, tool: step.tool, result });
      if (!result.ok) return { routed: true, completed: false, results };
    }
    return { routed: true, completed: true, results };
  }

  private executionOptions(context: TrustedBrainToolContext): ExecuteToolOptions {
    return {
      // Snapshot iterables once: a generator would otherwise be consumed by
      // the first preflight/execution and silently lose scopes on later steps.
      grantedScopes: Array.from(context.grantedScopes || []),
      ...(context.requestId ? { requestId: context.requestId } : {}),
      ...(context.idempotencyKey ? { idempotencyKey: context.idempotencyKey } : {}),
      ...(context.signal ? { signal: context.signal } : {}),
      ...(context.ownerApproval ? { ownerApproval: context.ownerApproval } : {}),
    };
  }
}
