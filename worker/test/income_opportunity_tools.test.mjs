import test from "node:test";
import assert from "node:assert/strict";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";
import { formatIncomeLeadOperatorAssessment, formatIncomeOpportunityLead, registerIncomeOpportunityTools } from "../src/income_opportunity_tools.ts";
import { registerIncomeSourceVerificationTool } from "../src/income_source_verification_tool.ts";

function createRouter(search) {
  const registry = new ToolRegistry();
  registerIncomeOpportunityTools(registry, search);
  return new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
}

function registerStubTool(registry, name) {
  registry.register({
    name,
    version: "test",
    description: "Registered test capability",
    requiredScopes: name.startsWith("marketplace.") ? ["owner:approval"] : [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value) => Boolean(value && typeof value === "object" && !Array.isArray(value)),
    execute: async () => ({ ok: true }),
    verify: (_input, output) => output.ok === true,
  });
}

const input = {
  country: "Pakistan",
  channels: ["freelance", "remote_employment", "microtasks", "google_programs"],
};

test("income result formatter preserves per-lead three-engine improvement handoffs", () => {
  const lines = formatIncomeLeadOperatorAssessment({
    status: "self_improvement_candidate",
    capabilityMatches: [{
      id: "business_research",
      label: "Source-linked business research and lead-list production",
      registeredTools: ["business.research.deliver"],
      missingTools: [],
      qualification: "wired_unqualified",
      missingQualifications: ["Independent artifact delivery qualification is absent."],
    }],
    capabilityGaps: ["Business research is registered but not independently qualified."],
    ownerRequirements: [],
    globalExecutionBlockers: ["Dedicated isolated host is not independently qualified."],
    selfImprovementPotential: true,
    recommendedNextStep: "send_gap_to_three_engine_evaluator",
    evidenceBasis: "title_and_search_snippet_only",
  });

  assert.ok(lines.some(line => /self_improvement_candidate/.test(line)));
  assert.ok(lines.some(line => /send_gap_to_three_engine_evaluator/.test(line)));
  assert.ok(lines.some(line => /Source-linked business research/.test(line)));
  assert.ok(lines.some(line => /wired_unqualified/.test(line)));
  assert.ok(lines.some(line => /Business research is registered/.test(line)));
  assert.ok(lines.some(line => /Dedicated isolated host/.test(line)));
  assert.ok(lines.some(line => /existing owner-approved mission and qualified isolated host/.test(line)));
  assert.ok(lines.some(line => /title and search snippet only/.test(line)));
});

test("income result formatter refuses malformed operator assessments", () => {
  assert.deepEqual(
    formatIncomeLeadOperatorAssessment({ status: "qualified", selfImprovementPotential: true }),
    ["JARVIS capability assessment malformed; treat this lead as unassessed."],
  );
  assert.deepEqual(
    formatIncomeLeadOperatorAssessment(null),
    ["JARVIS capability assessment unavailable; do not infer fit from the search result."],
  );
});


test("income discovery output includes the actual per-lead capability assessment", () => {
  const lines = formatIncomeOpportunityLead({
    title: "Business research assistant",
    url: "https://www.upwork.com/jobs/business-research",
    snippet: "Create source-linked business research and contact lists.",
    channel: "freelance",
    operatorAssessment: {
      status: "self_improvement_candidate",
      capabilityMatches: [{
        id: "business_research",
        label: "Source-linked business research",
        registeredTools: ["business.research.deliver"],
        missingTools: [],
        qualification: "wired_unqualified",
        missingQualifications: ["Independent delivery qualification is absent."],
      }],
      capabilityGaps: ["The business research tool is wired but not independently qualified."],
      ownerRequirements: [],
      globalExecutionBlockers: ["Dedicated isolated host qualification is absent."],
      selfImprovementPotential: true,
      recommendedNextStep: "send_gap_to_three_engine_evaluator",
      evidenceBasis: "title_and_search_snippet_only",
    },
  }, 0);

  assert.ok(lines.some(line => /1\\. Business research assistant — UNVERIFIED FREELANCE/.test(line)));
  assert.ok(lines.some(line => /https:\\/\\/www\\.upwork\\.com\\/jobs\\/business-research/.test(line)));
  assert.ok(lines.some(line => /JARVIS capability assessment: self_improvement_candidate/.test(line)));
  assert.ok(lines.some(line => /send_gap_to_three_engine_evaluator/.test(line)));
  assert.ok(lines.some(line => /wired_unqualified/.test(line)));
  assert.ok(lines.some(line => /Dedicated isolated host qualification is absent/.test(line)));
});

test("income discovery output fails closed when assessment is missing or URL is unsafe", () => {
  const missingAssessment = formatIncomeOpportunityLead({
    title: "Unassessed lead",
    url: "https://example.com/job",
    channel: "freelance",
  }, 0);
  assert.ok(missingAssessment.some(line => /assessment unavailable/.test(line)));
  assert.deepEqual(formatIncomeOpportunityLead({
    title: "Unsafe lead",
    url: "http://example.com/job",
    channel: "freelance",
  }, 0), []);
});

test("Income Operator searches multiple earning channels and marks every lead unverified", async () => {
  let query = "";
  const router = createRouter(async (q) => {
    query = q;
    return { query: q, results: [
      { title: "Freelance project", url: "https://www.upwork.com/jobs/example", snippet: "Project details" },
      { title: "Remote role", url: "https://www.linkedin.com/jobs/view/example", snippet: "Entry role" },
      { title: "Google program", url: "https://www.google.com/adsense/start/", snippet: "Eligibility details" },
      { title: "Insecure", url: "http://example.com/job", snippet: "Must be filtered" },
      { title: "Credential URL", url: "https://user:pass@example.com/job", snippet: "Must be filtered" },
    ] };
  });
  const result = await router.route({ tool: "income.opportunities.discover", input }, { grantedScopes: [], requestId: "income-1" });
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.match(query, /Pakistan/);
  assert.match(query, /worldwide and internationally/i);
  assert.match(query, /cross-border freelance work/i);
  assert.match(query, /countries served|residency restrictions/i);
  assert.match(query, /Google Opinion Rewards/);
  assert.match(query, /Execution operator: JARVIS/);
  assert.match(query, /not the account owner.s education, CV, employment history or personal skill list/i);
  assert.match(query, /No JARVIS execution capability is currently independently qualified/);
  assert.match(query, /Registered but unqualified capabilities; these are self-improvement targets only/i);
  assert.doesNotMatch(query, /Current independently qualified JARVIS execution capabilities:/);
  assert.equal(result.result.data.capabilitySummary.attestationStatus, "not_configured");
  assert.deepEqual(result.result.data.capabilitySummary.qualified, []);
  assert.doesNotMatch(query, /Microsoft Excel|food safety|Entry-level research/);
  assert.match(query, /withdrawal|payment methods/i);
  assert.equal(result.result.data.verification, "candidate_unverified");
  assert.deepEqual(result.result.data.results.map((lead) => lead.channel), [
    "freelance", "remote_employment", "google_programs",
  ]);
  assert.equal(result.result.data.limitations.length, 4);
  assert.equal(result.result.provenance.requestId, "income-1");
});

test("Income discovery labels only capabilities covered by a fresh owner-bound attestation as existing ability", async () => {
  const now = Date.now();
  const qualification = {
    evidence: { incomeSearchProviderHealth: true },
    attestation: {
      status: "verified",
      issuerId: "independent-qualification-authority",
      signingKeyId: "income-qualification-p256-v1",
      issuedAt: new Date(now - 1_000).toISOString(),
      expiresAt: new Date(now + 60_000).toISOString(),
      qualifiedCapabilities: ["incomeSearchProviderHealth"],
      evidenceReferences: [{
        qualification: "incomeSearchProviderHealth",
        evidenceId: "provider-health-live-probe",
        evidenceSha256: "a".repeat(64),
        qualifiedAt: new Date(now - 2_000).toISOString(),
      }],
    },
  };
  const search = async (query) => ({ query, results: [
    { title: "Potential project", url: "https://www.upwork.com/jobs/example", snippet: "Read-only candidate" },
  ] });
  const registry = new ToolRegistry();
  registerIncomeOpportunityTools(registry, search, async () => qualification);
  registerIncomeSourceVerificationTool(
    registry,
    search,
    async (url) => ({ finalUrl: url, httpStatus: 200, title: "Official terms", text: "Public provider terms and country payout guidance." }),
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-attested-capabilities" },
  );

  assert.equal(result.result.ok, true);
  const query = result.result.data.query;
  assert.match(query, /Current independently qualified JARVIS execution capabilities: Global opportunity discovery/);
  assert.match(query, /Registered but unqualified capabilities; these are self-improvement targets only, not existing execution ability: Read official eligibility/);
  assert.doesNotMatch(query, /Current independently qualified JARVIS execution capabilities: Read official eligibility/);
  assert.deepEqual(result.result.data.capabilitySummary.qualified, ["Global opportunity discovery"]);
  assert.ok(result.result.data.capabilitySummary.wiredUnqualified.includes(
    "Read official eligibility, fees, terms and payout pages; retain human verification gate"
  ));
  assert.equal(result.result.data.capabilitySummary.attestationStatus, "verified");
});


test("each income lead reports registered but unqualified JARVIS skills as improvement gaps", async () => {
  const registry = new ToolRegistry();
  registerIncomeOpportunityTools(
    registry,
    async (query) => ({
      query,
      results: [{
        title: "Business lead research for food packaging suppliers",
        url: "https://www.upwork.com/jobs/business-lead-research",
        snippet: "Build a source-linked list of food packaging companies, public business contacts and supplier decision makers.",
      }],
    }),
  );
  registerStubTool(registry, "business.research.deliver");
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-lead-capability-gap" },
  );

  assert.equal(result.result.ok, true);
  const assessment = result.result.data.results[0].operatorAssessment;
  assert.equal(assessment.status, "self_improvement_candidate");
  assert.equal(assessment.evidenceBasis, "title_and_search_snippet_only");
  assert.equal(assessment.capabilityMatches.length, 1);
  assert.equal(assessment.capabilityMatches[0].id, "business_research");
  assert.deepEqual(assessment.capabilityMatches[0].registeredTools, ["business.research.deliver"]);
  assert.equal(assessment.capabilityMatches[0].qualification, "wired_unqualified");
  assert.equal(assessment.capabilityMatches[0].missingTools.length, 0);
  assert.equal(assessment.capabilityMatches[0].missingQualifications.length, 2);
  assert.match(assessment.capabilityGaps[0], /not independently qualified/i);
  assert.equal(assessment.selfImprovementPotential, true);
  assert.equal(assessment.recommendedNextStep, "send_gap_to_three_engine_evaluator");
  assert.ok(assessment.globalExecutionBlockers.length > 0);
});

test("spreadsheet work is a concrete improvement gap when the required Sheets tools are absent", async () => {
  const router = createRouter(async (query) => ({
    query,
    results: [{
      title: "Prepare Excel workbook and Google Sheets dashboard",
      url: "https://www.freelancer.com/jobs/spreadsheet-dashboard",
      snippet: "Create and deliver an Excel workbook with pivot tables, formulas and a shareable Google Sheets dashboard for client review.",
    }],
  }));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-spreadsheet-gap" },
  );
  assert.equal(result.result.ok, true);
  const assessment = result.result.data.results[0].operatorAssessment;
  assert.equal(assessment.status, "self_improvement_candidate");
  assert.equal(assessment.capabilityMatches[0].id, "spreadsheet_delivery");
  assert.equal(assessment.capabilityMatches[0].qualification, "missing");
  assert.deepEqual(assessment.capabilityMatches[0].missingTools, [
    "google.sheets.create", "google.sheets.write", "google.sheets.share",
  ]);
  assert.equal(assessment.selfImprovementPotential, true);
  assert.equal(assessment.recommendedNextStep, "send_gap_to_three_engine_evaluator");
});

test("human licence or presence requirements block automatic self-improvement matching", async () => {
  const router = createRouter(async (query) => ({
    query,
    results: [{
      title: "Licensed medical reviewer required on site",
      url: "https://www.linkedin.com/jobs/view/medical-reviewer",
      snippet: "The worker must hold an active professional licence, attend in person and provide clinical decisions for patient care.",
    }],
  }));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-human-requirement" },
  );
  assert.equal(result.result.ok, true);
  const assessment = result.result.data.results[0].operatorAssessment;
  assert.equal(assessment.status, "owner_requirement_review");
  assert.equal(assessment.selfImprovementPotential, false);
  assert.equal(assessment.recommendedNextStep, "owner_review_required");
  assert.ok(assessment.ownerRequirements.length >= 2);
});

test("sparse search snippets cannot be promoted to fit or self-improvement claims", async () => {
  const router = createRouter(async (query) => ({
    query,
    results: [{
      title: "Remote online work",
      url: "https://www.upwork.com/jobs/remote-work",
      snippet: "Details available.",
    }],
  }));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-insufficient-details" },
  );
  assert.equal(result.result.ok, true);
  const assessment = result.result.data.results[0].operatorAssessment;
  assert.equal(assessment.status, "insufficient_listing_details");
  assert.equal(assessment.selfImprovementPotential, false);
  assert.equal(assessment.recommendedNextStep, "verify_full_listing_before_fit");
});

test("qualified capability matches still require a practical task test before commitment", async () => {
  const now = Date.now();
  const qualifications = {
    evidence: {
      businessResearchDeliveryQualified: true,
      artifactDeliveryQualified: true,
    },
    attestation: {
      status: "verified",
      issuerId: "independent-qualification-authority",
      signingKeyId: "income-qualification-p256-v1",
      issuedAt: new Date(now - 1_000).toISOString(),
      expiresAt: new Date(now + 60_000).toISOString(),
      qualifiedCapabilities: ["businessResearchDeliveryQualified", "artifactDeliveryQualified"],
      evidenceReferences: [
        {
          qualification: "businessResearchDeliveryQualified",
          evidenceId: "business-research-qualification",
          evidenceSha256: "a".repeat(64),
          qualifiedAt: new Date(now - 2_000).toISOString(),
        },
        {
          qualification: "artifactDeliveryQualified",
          evidenceId: "artifact-delivery-qualification",
          evidenceSha256: "b".repeat(64),
          qualifiedAt: new Date(now - 2_000).toISOString(),
        },
      ],
    },
  };
  const registry = new ToolRegistry();
  registerIncomeOpportunityTools(
    registry,
    async (query) => ({
      query,
      results: [{
        title: "Business lead research for food packaging companies",
        url: "https://www.upwork.com/jobs/business-lead-research-qualified",
        snippet: "Research suppliers, verify company websites and create a source-linked list of public business contact details for a client.",
      }],
    }),
    async () => qualifications,
  );
  registerStubTool(registry, "business.research.deliver");
  registerStubTool(registry, "marketplace.peopleperhour.deliverables.submit");
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-qualified-still-test" },
  );
  assert.equal(result.result.ok, true);
  const assessment = result.result.data.results[0].operatorAssessment;
  assert.equal(assessment.status, "candidate_capability_match_requires_test");
  assert.equal(assessment.capabilityMatches[0].qualification, "qualified");
  assert.equal(assessment.selfImprovementPotential, false);
  assert.equal(assessment.recommendedNextStep, "run_practical_task_test_before_commitment");
  assert.equal(assessment.evidenceBasis, "title_and_search_snippet_only");
});

test("discovery refuses to return a result when its qualification expires during the search", async () => {
  const now = Date.now();
  const qualification = {
    evidence: { incomeSearchProviderHealth: true },
    attestation: {
      status: "verified",
      issuerId: "independent-qualification-authority",
      signingKeyId: "income-qualification-p256-v1",
      issuedAt: new Date(now - 1_000).toISOString(),
      expiresAt: new Date(now + 10).toISOString(),
      qualifiedCapabilities: ["incomeSearchProviderHealth"],
      evidenceReferences: [{
        qualification: "incomeSearchProviderHealth",
        evidenceId: "short-lived-provider-health-probe",
        evidenceSha256: "c".repeat(64),
        qualifiedAt: new Date(now - 2_000).toISOString(),
      }],
    },
  };
  const registry = new ToolRegistry();
  registerIncomeOpportunityTools(
    registry,
    async (query) => {
      await new Promise((resolve) => setTimeout(resolve, 30));
      return { query, results: [] };
    },
    async () => qualification,
  );
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-expired-during-search" },
  );

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, false);
  assert.match(result.result.error, /postcondition|verification/i);
});

test("Income Operator rejects malformed inputs before searching", async () => {
  let calls = 0;
  const router = createRouter(async (query) => { calls += 1; return { query, results: [] }; });
  const invalid = [
    { ...input, country: " " },
    { ...input, ownerSkills: ["Excel"] },
    { ...input, extra: true },
    { ...input, channels: ["unknown"] },
    { ...input, channels: ["freelance", "freelance"] },
    { ...input, extra: true },
  ];
  for (const value of invalid) {
    const result = await router.route({ tool: "income.opportunities.discover", input: value }, { grantedScopes: [] });
    assert.equal(result.routed, true);
    assert.equal(result.result.ok, false);
  }
  assert.equal(calls, 0);
});

test("Income Operator rejects destination-changing URL truncation and blank titles", async () => {
  const oversized = "https://example.com/" + "x".repeat(2100);
  const router = createRouter(async (query) => ({ query, results: [
    { title: "Oversized URL", url: oversized, snippet: "must be rejected" },
    { title: "   ", url: "https://example.com/blank-title", snippet: "must be rejected" },
    { title: "Valid candidate", url: "https://www.upwork.com/jobs/valid", snippet: "kept" },
  ] }));
  const result = await router.route(
    { tool: "income.opportunities.discover", input },
    { grantedScopes: [], requestId: "income-safe-destination" },
  );
  assert.equal(result.result.ok, true);
  assert.deepEqual(result.result.data.results.map((item) => item.title), ["Valid candidate"]);
  assert.equal(result.result.data.results[0].url, "https://www.upwork.com/jobs/valid");
});

test("Income Operator bounds results, deduplicates links and rejects unsafe URLs", async () => {
  const router = createRouter(async (query) => ({ query, results: [
    { title: "One", url: "https://example.com/a", snippet: "safe" },
    { title: "Duplicate", url: "https://example.com/a", snippet: "duplicate" },
    { title: "Unsafe", url: "javascript:alert(1)", snippet: "unsafe" },
    ...Array.from({ length: 12 }, (_, i) => ({ title: "Result " + i, url: "https://example.com/" + i, snippet: "result" })),
  ] }));
  const result = await router.route({ tool: "income.opportunities.discover", input }, { grantedScopes: [] });
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.results.length, 8);
  assert.equal(new Set(result.result.data.results.map((lead) => lead.url)).size, 8);
});
