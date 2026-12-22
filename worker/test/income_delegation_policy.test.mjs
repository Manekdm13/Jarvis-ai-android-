import test from "node:test";
import assert from "node:assert/strict";
import { getIncomeDelegationPolicy, registerIncomeDelegationPolicyTool } from "../src/income_delegation_policy.ts";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

test("income delegation policy allows autonomous public research and private drafts only", async () => {
  const registry = new ToolRegistry();
  registerIncomeDelegationPolicyTool(registry);
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.delegation.policy.read", input: {} },
    { grantedScopes: [], requestId: "income-delegation-policy" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  const policy = result.result.data;
  assert.equal(policy.owner, "Faizan");
  assert.equal(policy.operator, "JARVIS");
  assert.equal(policy.defaultSpendLimit.amount, 0);
  assert.ok(policy.autonomousActions.some((item) => /public business websites/i.test(item)));
  assert.ok(policy.approvalRequiredActions.some((item) => /submit a proposal/i.test(item)));
  assert.ok(policy.approvalRequiredActions.some((item) => /Share files externally/i.test(item)));
  assert.ok(policy.prohibitedActions.some((item) => /Move money/i.test(item)));
});

test("delegation policy returns defensive copies and cannot be mutated by callers", () => {
  const first = getIncomeDelegationPolicy();
  first.autonomousActions.push("unsafe action");
  first.defaultSpendLimit.amount = 500;
  const second = getIncomeDelegationPolicy();
  assert.equal(second.autonomousActions.includes("unsafe action"), false);
  assert.equal(second.defaultSpendLimit.amount, 0);
});
