import test from "node:test";
import assert from "node:assert/strict";
import {
  MemoryOwnerApprovalConsumptionStore,
  ToolRegistry,
} from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import { registerCoreTools } from "../src/core_tools.ts";
import {
  buildIncomeImprovementMissionPlan,
  registerIncomeImprovementMissionTools,
} from "../src/income_improvement_mission_tools.ts";

const qualification = async () => ({
  evidence: {},
  attestation: {
    status: "not_configured",
    issuerId: null,
    signingKeyId: null,
    issuedAt: null,
    expiresAt: null,
    qualifiedCapabilities: [],
    evidenceReferences: [],
  },
});

const baseListing = {
  listing_title: "Google Sheets spreadsheet workflow assistant",
  listing_description:
    "Build and maintain a detailed Google Sheets workbook for a growing online business. " +
    "The successful operator will create a multi-tab workbook, populate rows from source data, " +
    "add formulas, validate the information, and share the finished sheet with the client. " +
    "The task requires a repeatable and tested spreadsheet delivery capability.",
  listing_url: "https://example.com/jobs/sheets-assistant",
  country: "Pakistan",
};

function canonical(value) {
  if (value === null || typeof value !== "object") return JSON.stringify(value);
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  return "{" + Object.keys(value).sort().map(key =>
    JSON.stringify(key) + ":" + canonical(value[key])
  ).join(",") + "}";
}

function setup(options = {}) {
  const registry = new ToolRegistry(
    undefined,
    new MemoryOwnerApprovalConsumptionStore(),
  );
  registerCoreTools(registry);
  const persisted = [];
  const registeredTools = () => registry.list().map(tool => tool.name);
  registerIncomeImprovementMissionTools(
    registry,
    "redmi-owner",
    registeredTools,
    options.loadQualification || qualification,
    async (input, ownerDeviceId) => {
      persisted.push({ input, ownerDeviceId });
      return {
        missionId: input.mission_id,
        state: "created",
        contractSha256: "b".repeat(64),
        workflowId: input.mission_id,
        createdAtMillis: 1_800_000_000_000,
        ...(options.persistedOverride || {}),
      };
    },
  );
  return {
    registry,
    router: new BrainToolRouter(registry, registeredTools()),
    persisted,
  };
}

async function prepare(router, listing = baseListing) {
  const result = await router.route({
    tool: "income.operator.improvement.prepare",
    input: listing,
  }, { grantedScopes: [], requestId: "income-prepare-test" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  return result.result.data;
}

test("income improvement plan binds the full listing into a bounded evaluator-growth-execution-QA mission", () => {
  const plan = buildIncomeImprovementMissionPlan({
    ...baseListing,
    mission_id: "income-0123456789abcdef0123456789abcdef",
    capability_snapshot_sha256: "a".repeat(64),
  }, ["math.calculate", "income.operator.improvement.prepare"]);

  assert.equal(plan.assessment.status, "improvement_candidate");
  assert.deepEqual(plan.assessment.missing_tools, [
    "google.sheets.create",
    "google.sheets.share",
    "google.sheets.write",
  ]);
  assert.equal(plan.input.plan.length, 5);
  assert.deepEqual(plan.input.plan.map(task => task.id), [
    "evaluate_gap",
    "design_growth",
    "implement_capability",
    "independent_quality",
    "practical_task_test",
  ]);
  assert.deepEqual(plan.input.plan.map(task => task.depends_on), [
    [],
    ["evaluate_gap"],
    ["design_growth"],
    ["implement_capability"],
    ["independent_quality"],
  ]);
  assert.equal(plan.input.allowed_paths.includes("worker/src"), true);
  assert.equal(plan.input.allowed_paths.includes("app/src/main"), false);
  assert.equal(plan.input.resource_limits.max_parallel_tasks, 1);
  assert.equal(plan.input.resource_limits.max_attempts, 2);
  assert.equal(plan.input.retry_budget, 1);
  assert.match(plan.input.objective, /Full listing description/);
  assert.match(plan.input.objective, /Never create an account, contact a client/);
});

test("income improvement planner refuses human-only and legal qualification gaps", () => {
  const listing = {
    ...baseListing,
    listing_title: "Certified professional spreadsheet adviser",
    listing_description: baseListing.listing_description +
      " A current professional certification and licence are required before applying.",
  };
  const plan = buildIncomeImprovementMissionPlan({
    ...listing,
    mission_id: "income-1123456789abcdef0123456789abcdef",
    capability_snapshot_sha256: "c".repeat(64),
  }, []);

  assert.equal(plan.assessment.status, "owner_review_required");
  assert.ok(plan.assessment.blockers.some(item => /licence|certification/i.test(item)));
});

test("income improvement planner does not create code missions for already registered capability", () => {
  const plan = buildIncomeImprovementMissionPlan({
    ...baseListing,
    mission_id: "income-2123456789abcdef0123456789abcdef",
    capability_snapshot_sha256: "d".repeat(64),
  }, [
    "google.sheets.create",
    "google.sheets.write",
    "google.sheets.share",
  ]);

  assert.equal(plan.assessment.status, "no_software_gap");
  assert.equal(plan.assessment.missing_tools.length, 0);
  assert.ok(plan.assessment.blockers.some(item => /independent production qualification/i.test(item)));
});

test("income improvement planner rejects incomplete listing details and unsafe URLs", () => {
  for (const listing of [
    { ...baseListing, listing_description: "Too short." },
    { ...baseListing, listing_url: "http://example.com/job" },
    { ...baseListing, listing_url: "https://user:password@example.com/job" },
  ]) {
    assert.throws(() => buildIncomeImprovementMissionPlan({
      ...listing,
      mission_id: "income-3123456789abcdef0123456789abcdef",
      capability_snapshot_sha256: "e".repeat(64),
    }, []));
  }
});

test("preparation returns an exact approval command but never persists or starts a mission", async () => {
  const { router, persisted } = setup();
  const prepared = await prepare(router);

  assert.equal(prepared.status, "ready_for_owner_review");
  assert.equal(prepared.externalActionPerformed, false);
  assert.equal(persisted.length, 0);
  assert.equal(prepared.missionPreview.task_count, 5);
  assert.deepEqual(prepared.missionPreview.allowed_paths, [
    "worker/src", "worker/test", "scripts", "tests", "docs",
  ]);
  assert.match(prepared.approvalCommand,
    /^approve tool income\.operator\.improvement\.create \{/);

  const input = JSON.parse(prepared.approvalCommand.slice(
    "approve tool income.operator.improvement.create ".length,
  ));
  assert.match(input.mission_id, /^income-[a-f0-9]{32}$/);
  assert.match(input.capability_snapshot_sha256, /^[a-f0-9]{64}$/);
  assert.equal(input.listing_description, baseListing.listing_description);
});

test("preparation stops for owner requirements and does not issue an approval command", async () => {
  const { router, persisted } = setup();
  const prepared = await prepare(router, {
    ...baseListing,
    listing_title: "Certified spreadsheet adviser",
    listing_description: baseListing.listing_description +
      " Applicants must hold a professional certification and current licence.",
  });

  assert.equal(prepared.status, "owner_review_required");
  assert.equal(prepared.externalActionPerformed, false);
  assert.equal(prepared.approvalCommand, undefined);
  assert.equal(persisted.length, 0);
});

test("canonical mission creation is impossible without fresh owner approval scope", async () => {
  const { router, persisted } = setup();
  const prepared = await prepare(router);
  const input = JSON.parse(prepared.approvalCommand.slice(
    "approve tool income.operator.improvement.create ".length,
  ));
  const result = await router.route({
    tool: "income.operator.improvement.create",
    input,
  }, { grantedScopes: [], requestId: "income-create-unauthorized" });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /permission is not granted|approval/i);
  assert.equal(persisted.length, 0);
});

test("exact device-credential approval persists one canonical mission but keeps source execution disabled", async () => {
  const { router, persisted } = setup();
  const prepared = await prepare(router);
  const input = JSON.parse(prepared.approvalCommand.slice(
    "approve tool income.operator.improvement.create ".length,
  ));
  const toolName = "income.operator.improvement.create";
  const result = await router.route({
    tool: toolName,
    input,
  }, {
    grantedScopes: ["owner:approval"],
    requestId: "income-create-authorized",
    ownerApproval: {
      approvalId: "owner-approval-income-0001",
      toolName,
      inputCanonical: canonical(input),
      expiresAt: Date.now() + 60_000,
    },
  });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.status, "created");
  assert.equal(result.result.data.missionId, input.mission_id);
  assert.equal(result.result.data.executionEnabled, false);
  assert.equal(result.result.data.marketplaceActionsEnabled, false);
  assert.equal(persisted.length, 1);
  assert.equal(persisted[0].ownerDeviceId, "redmi-owner");
  assert.equal(persisted[0].input.mission_id, input.mission_id);
});

test("mission creation fails closed when D1 or Workflow read-back identity is inconsistent", async () => {
  const invalidReadbacks = [
    { missionId: "different-mission" },
    { workflowId: "different-workflow" },
    { state: "dispatching" },
    { contractSha256: "not-a-digest" },
    { createdAtMillis: Number.MAX_SAFE_INTEGER + 1 },
  ];
  for (const [index, persistedOverride] of invalidReadbacks.entries()) {
    const { router, persisted } = setup({ persistedOverride });
    const prepared = await prepare(router);
    const input = JSON.parse(prepared.approvalCommand.slice(
      "approve tool income.operator.improvement.create ".length,
    ));
    const toolName = "income.operator.improvement.create";
    const result = await router.route({
      tool: toolName,
      input,
    }, {
      grantedScopes: ["owner:approval"],
      requestId: "income-create-bad-readback-" + index,
      ownerApproval: {
        approvalId: "owner-approval-income-bad-readback-" + index,
        toolName,
        inputCanonical: canonical(input),
        expiresAt: Date.now() + 60_000,
      },
    });

    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
    assert.match(result.result.error, /Reconcile mission/);
    assert.equal(persisted.length, 1);
  }
});

test("changed JARVIS capability inventory invalidates the prepared mission approval", async () => {
  const { router, registry, persisted } = setup();
  const prepared = await prepare(router);
  const input = JSON.parse(prepared.approvalCommand.slice(
    "approve tool income.operator.improvement.create ".length,
  ));
  registry.register({
    name: "new.capability.tool",
    version: "test",
    description: "New Google Sheets integration",
    requiredScopes: [],
    timeoutMs: 1000,
    idempotent: true,
    maxAttempts: 1,
    validate: value => value !== null && typeof value === "object" && !Array.isArray(value),
    execute: async () => ({ ok: true }),
    verify: (_value, output) => output.ok === true,
  });
  const toolName = "income.operator.improvement.create";
  const result = await router.route({
    tool: toolName,
    input,
  }, {
    grantedScopes: ["owner:approval"],
    requestId: "income-create-stale-snapshot",
    ownerApproval: {
      approvalId: "owner-approval-income-0002",
      toolName,
      inputCanonical: canonical(input),
      expiresAt: Date.now() + 60_000,
    },
  });

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /capabilities or independent qualification changed/i);
  assert.equal(persisted.length, 0);
});
