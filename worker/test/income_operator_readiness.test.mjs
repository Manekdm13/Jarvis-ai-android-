import test from "node:test";
import assert from "node:assert/strict";
import {
  assessIncomeOperatorReadiness,
  registerIncomeOperatorReadinessTool,
} from "../src/income_operator_readiness.ts";
import { ToolRegistry } from "../src/tool_registry.ts";
import { BrainToolRouter } from "../src/tool_router.ts";

const allRequiredTools = [
  "income.opportunities.discover",
  "income.opportunities.verify.sources",
  "business.research.deliver",
  "income.writing.artifact.create",
  "google.sheets.create",
  "google.sheets.write",
  "google.sheets.share",
  "owner.session.verify",
  "marketplace.fiverr.oauth.status",
  "marketplace.fiverr.seller.profile.read",
  "marketplace.fiverr.inbox.read",
  "marketplace.fiverr.inbox.message.send",
  "marketplace.fiverr.orders.read",
  "marketplace.fiverr.gigs.read",
  "marketplace.peopleperhour.account.status",
  "marketplace.peopleperhour.projects.search",
  "marketplace.peopleperhour.projects.recommended",
  "marketplace.peopleperhour.projects.read",
  "marketplace.peopleperhour.proposals.submit",
  "marketplace.peopleperhour.proposals.list",
  "marketplace.peopleperhour.workstreams.list",
  "marketplace.peopleperhour.workstreams.read",
  "marketplace.peopleperhour.earnings.read",
  "marketplace.peopleperhour.invoices.read",
  "marketplace.peopleperhour.invoices.create",
  "marketplace.services.listings.publish",
  "income.delegation.policy.read",
  "firecracker.task.execute",
  "firecracker.task.attestation.read",
  "marketplace.peopleperhour.deliverables.submit",
  "marketplace.earnings.read",
  "marketplace.payouts.read",
  "payout.adapter.destination.read",
  "payout.adapter.withdrawal.submit",
  "payout.adapter.withdrawal.read",
  "payout.destination.verify",
  "android.apps.install",
];

const allQualifications = {
  incomeSearchProviderHealth: true,
  incomeSourceReaderQualified: true,
  peoplePerHourMarketplaceQualified: true,
  fiverrApiScopesQualified: true,
  serviceListingPublishingQualified: true,
  businessResearchDeliveryQualified: true,
  googleSheetsIntegrationQualified: true,
  ownerAuthenticationQualified: true,
  ownerDelegationPolicyQualified: true,
  dedicatedHostAttested: true,
  artifactDeliveryQualified: true,
  writingArtifactDeliveryQualified: true,
  peoplePerHourEarningsQualified: true,
  payoutAdapterQualified: true,
  payoutDestinationVerified: true,
  androidInstallerQualified: true,
};

function attestationFor(qualifications) {
  const keys = Object.keys(qualifications).sort();
  const issuedAt = Date.now() - 1_000;
  return {
    status: "verified",
    issuerId: "independent-qualification-authority",
    signingKeyId: "income-qualification-p256-v1",
    issuedAt: new Date(issuedAt).toISOString(),
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
    qualifiedCapabilities: keys,
    evidenceReferences: keys.map((qualification, index) => ({
      qualification,
      evidenceId: "evidence-" + index,
      evidenceSha256: String(index).padStart(64, "0"),
      qualifiedAt: new Date(issuedAt - 500).toISOString(),
    })),
  };
}

const allQualificationsAttestation = attestationFor(allQualifications);

test("current JARVIS income tools are not mistaken for end-to-end work capability", () => {
  const result = assessIncomeOperatorReadiness([
    "income.opportunities.discover",
    "income.opportunities.verify.sources",
    "business.research.deliver",
    "income.writing.artifact.create",
    "marketplace.peopleperhour.deliverables.submit",
    "freelance.evaluate",
    "freelance.proposal.draft",
  ]);

  assert.equal(result.incomeWorkflowReady, false);
  assert.equal(result.businessResearchReady, false);
  assert.equal(result.appInstallationReady, false);
  assert.equal(result.endToEndOperatorReady, false);
  assert.equal(result.capabilities.find((item) => item.id === "opportunity_discovery")?.status,
    "wired_unqualified");
  assert.equal(result.capabilities.find((item) => item.id === "official_source_verification")?.status,
    "wired_unqualified");
  assert.equal(result.capabilities.find((item) => item.id === "marketplace_access")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "fiverr_official_api")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "owner_profile_service_listings")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "business_research_delivery")?.status,
    "wired_unqualified");
  assert.equal(result.capabilities.find((item) => item.id === "writing_artifact_delivery")?.status,
    "wired_unqualified");
  assert.equal(result.capabilities.find((item) => item.id === "google_sheets_delivery")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "owner_authenticated_session")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "dedicated_work_executor")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "user_payout_destination")?.status,
    "missing");
  assert.ok(result.limitations.some((item) => /evidence candidates only/i.test(item)));
  assert.ok(result.limitations.some((item) => /Service offers remain drafts/i.test(item)));
  assert.ok(result.limitations.some((item) => /Fiverr API access requires an approved confidential OAuth client/i.test(item)));
});

test("tool names without independent production qualification never enable readiness", () => {
  const result = assessIncomeOperatorReadiness(allRequiredTools);

  assert.equal(result.incomeWorkflowReady, false);
  assert.equal(result.businessResearchReady, false);
  assert.equal(result.appInstallationReady, false);
  assert.equal(result.endToEndOperatorReady, false);
  assert.ok(result.capabilities.every((item) => item.status === "wired_unqualified"));
});

test("all required capabilities qualify only when tools and independent evidence are both present", () => {
  const result = assessIncomeOperatorReadiness(allRequiredTools, allQualifications, allQualificationsAttestation);

  assert.equal(result.incomeWorkflowReady, true);
  assert.equal(result.businessResearchReady, true);
  assert.equal(result.appInstallationReady, true);
  assert.equal(result.endToEndOperatorReady, true);
  assert.ok(result.capabilities.every((item) => item.status === "qualified"));
});

test("end-to-end income readiness requires a qualified payout adapter separately from destination verification", () => {
  const withoutAdapter = assessIncomeOperatorReadiness(
    allRequiredTools.filter(name => !name.startsWith("payout.adapter.")),
    allQualifications,
    allQualificationsAttestation,
  );
  assert.equal(withoutAdapter.incomeWorkflowReady, false);
  assert.equal(withoutAdapter.endToEndOperatorReady, false);
  assert.equal(withoutAdapter.capabilities.find(item => item.id === "payout_adapter")?.status, "missing");
  assert.equal(withoutAdapter.capabilities.find(item => item.id === "user_payout_destination")?.status, "qualified");

  const toolsWithoutQualification = { ...allQualifications };
  delete toolsWithoutQualification.payoutAdapterQualified;
  const unqualifiedAdapter = assessIncomeOperatorReadiness(
    allRequiredTools,
    toolsWithoutQualification,
    attestationFor(toolsWithoutQualification),
  );
  assert.equal(unqualifiedAdapter.incomeWorkflowReady, false);
  assert.equal(unqualifiedAdapter.capabilities.find(item => item.id === "payout_adapter")?.status, "wired_unqualified");
});

test("a missing tool or missing qualification blocks the whole income workflow", () => {
  const result = assessIncomeOperatorReadiness(
    allRequiredTools.filter((name) => name !== "marketplace.peopleperhour.deliverables.submit"),
    allQualifications,
    allQualificationsAttestation,
  );

  assert.equal(result.incomeWorkflowReady, false);
  assert.equal(result.capabilities.find((item) => item.id === "artifact_quality_and_delivery")?.status,
    "missing");
  assert.equal(result.capabilities.find((item) => item.id === "writing_artifact_delivery")?.status,
    "missing");
});

test("writing delivery requires its own signed qualification and both artifact and WorkStream tools", () => {
  const result = assessIncomeOperatorReadiness(
    allRequiredTools.filter((name) => name !== "income.writing.artifact.create"),
    allQualifications,
    allQualificationsAttestation,
  );
  assert.equal(result.incomeWorkflowReady, false);
  assert.equal(result.capabilities.find((item) => item.id === "writing_artifact_delivery")?.status, "missing");

  const missingEvidence = { ...allQualifications };
  delete missingEvidence.writingArtifactDeliveryQualified;
  const unqualified = assessIncomeOperatorReadiness(
    allRequiredTools,
    missingEvidence,
    attestationFor(missingEvidence),
  );
  assert.equal(unqualified.incomeWorkflowReady, false);
  assert.equal(unqualified.capabilities.find((item) => item.id === "writing_artifact_delivery")?.status, "wired_unqualified");
});

test("business research is not ready for a Google Sheets client brief without Sheets tools", () => {
  const result = assessIncomeOperatorReadiness(
    allRequiredTools.filter((name) => !name.startsWith("google.sheets.")),
    allQualifications,
    allQualificationsAttestation,
  );
  assert.equal(result.businessResearchReady, false);
  assert.equal(result.businessResearchCsvReady, true);
  assert.equal(result.incomeWorkflowReady, true);
  assert.equal(result.capabilities.find((item) => item.id === "business_research_delivery")?.status, "qualified");
  assert.equal(result.capabilities.find((item) => item.id === "google_sheets_delivery")?.status, "missing");
});

test("optional Sheets, Fiverr and service-listing integrations do not block a qualified core income route", () => {
  const tools = allRequiredTools.filter((name) =>
    !name.startsWith("google.sheets.") &&
    !name.startsWith("marketplace.fiverr.") &&
    name !== "marketplace.services.listings.publish" &&
    name !== "android.apps.install"
  );
  const result = assessIncomeOperatorReadiness(tools, allQualifications, allQualificationsAttestation);

  assert.equal(result.incomeWorkflowReady, true);
  assert.equal(result.businessResearchCsvReady, true);
  assert.equal(result.businessResearchReady, false);
  assert.equal(result.appInstallationReady, false);
  assert.equal(result.endToEndOperatorReady, true);
  assert.equal(result.capabilities.find((item) => item.id === "google_sheets_delivery")?.status, "missing");
  assert.equal(result.capabilities.find((item) => item.id === "owner_profile_service_listings")?.status, "missing");
  assert.equal(result.capabilities.find((item) => item.id === "fiverr_official_api")?.status, "missing");
});

test("Google Sheets business research is not ready without authenticated owner sessions", () => {
  const result = assessIncomeOperatorReadiness(
    allRequiredTools.filter((name) => name !== "owner.session.verify"),
    allQualifications,
    allQualificationsAttestation,
  );
  assert.equal(result.businessResearchReady, false);
  assert.equal(result.businessResearchCsvReady, false);
  assert.equal(result.capabilities.find((item) => item.id === "google_sheets_delivery")?.status, "qualified");
  assert.equal(result.capabilities.find((item) => item.id === "owner_authenticated_session")?.status, "missing");
});

test("Brain can request an honest live readiness inventory", async () => {
  const registry = new ToolRegistry();
  registry.register({
    name: "income.opportunities.discover",
    version: "1.0.0",
    description: "Test discovery wiring",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value) => Boolean(value && typeof value === "object" && !Array.isArray(value)),
    execute: async () => ({ ok: true }),
    verify: (_input, output) => output.ok === true,
  });
  registerIncomeOperatorReadinessTool(registry);
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.operator.readiness", input: {} },
    { grantedScopes: [], requestId: "income-readiness-live" },
  );

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.incomeWorkflowReady, false);
  assert.equal(result.result.data.endToEndOperatorReady, false);
});


test("readiness tool consumes only the loaded signed-qualification evidence", async () => {
  const registry = new ToolRegistry();
  registry.register({
    name: "income.opportunities.discover",
    version: "1.0.0",
    description: "Opportunity discovery wiring for attestation integration test",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value) => Boolean(value && typeof value === "object" && !Array.isArray(value)),
    execute: async () => ({ ok: true }),
    verify: (_input, output) => output.ok === true,
  });
  const attestation = {
    status: "verified",
    issuerId: "independent-qualification-authority",
    signingKeyId: "income-qualification-p256-v1",
    issuedAt: new Date(Date.now() - 1_000).toISOString(),
    expiresAt: new Date(Date.now() + 60_000).toISOString(),
    qualifiedCapabilities: ["incomeSearchProviderHealth"],
    evidenceReferences: [{
      qualification: "incomeSearchProviderHealth",
      evidenceId: "provider-health-live-probe",
      evidenceSha256: "a".repeat(64),
      qualifiedAt: new Date(Date.now() - 2_000).toISOString(),
    }],
  };
  registerIncomeOperatorReadinessTool(registry, async () => ({
    evidence: { incomeSearchProviderHealth: true },
    attestation,
  }));
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.operator.readiness", input: {} },
    { grantedScopes: [], requestId: "income-readiness-attested" },
  );

  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.qualificationAttestation.status, "verified");
  assert.equal(result.result.data.capabilities.find((item) => item.id === "opportunity_discovery")?.status, "qualified");
  assert.equal(result.result.data.incomeWorkflowReady, false);
});

test("a failing attestation loader cannot qualify tools", async () => {
  const registry = new ToolRegistry();
  registry.register({
    name: "income.opportunities.discover",
    version: "1.0.0",
    description: "Opportunity discovery wiring for rejected attestation test",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value) => Boolean(value && typeof value === "object" && !Array.isArray(value)),
    execute: async () => ({ ok: true }),
    verify: (_input, output) => output.ok === true,
  });
  registerIncomeOperatorReadinessTool(registry, async () => {
    throw new Error("Untrusted qualification service unavailable.");
  });
  const router = new BrainToolRouter(registry, registry.list().map((tool) => tool.name));
  const result = await router.route(
    { tool: "income.operator.readiness", input: {} },
    { grantedScopes: [], requestId: "income-readiness-loader-failure" },
  );
  assert.equal(result.routed, true);
  assert.equal(result.result.ok, true);
  assert.equal(result.result.data.qualificationAttestation.status, "rejected");
  assert.equal(result.result.data.capabilities.find((item) => item.id === "opportunity_discovery")?.status, "wired_unqualified");
});

test("Fiverr API access requires all documented scope adapters and independent live qualification", () => {
  const tools = [
    "marketplace.fiverr.oauth.status",
    "marketplace.fiverr.seller.profile.read",
    "marketplace.fiverr.inbox.read",
    "marketplace.fiverr.inbox.message.send",
    "marketplace.fiverr.orders.read",
    "marketplace.fiverr.gigs.read",
  ];
  const wired = assessIncomeOperatorReadiness(tools);
  assert.equal(wired.capabilities.find((item) => item.id === "fiverr_official_api")?.status, "wired_unqualified");
  const fiverrEvidence = { fiverrApiScopesQualified: true };
  const qualified = assessIncomeOperatorReadiness(tools, fiverrEvidence, attestationFor(fiverrEvidence));
  assert.equal(qualified.capabilities.find((item) => item.id === "fiverr_official_api")?.status, "qualified");
  const incomplete = assessIncomeOperatorReadiness(
    tools.filter((name) => name !== "marketplace.fiverr.inbox.message.send"),
    fiverrEvidence,
    attestationFor(fiverrEvidence),
  );
  assert.equal(incomplete.capabilities.find((item) => item.id === "fiverr_official_api")?.status, "missing");
});

test("expired or incomplete signed evidence cannot promote capabilities in the pure evaluator", () => {
  const expired = {
    ...allQualificationsAttestation,
    expiresAt: new Date(Date.now() - 1).toISOString(),
  };
  const expiredResult = assessIncomeOperatorReadiness(allRequiredTools, allQualifications, expired);
  assert.equal(expiredResult.incomeWorkflowReady, false);
  assert.ok(expiredResult.capabilities.every((item) => item.status !== "qualified"));

  const incomplete = {
    ...allQualificationsAttestation,
    evidenceReferences: allQualificationsAttestation.evidenceReferences.slice(1),
  };
  const incompleteResult = assessIncomeOperatorReadiness(allRequiredTools, allQualifications, incomplete);
  assert.equal(incompleteResult.incomeWorkflowReady, false);
  assert.ok(incompleteResult.capabilities.every((item) => item.status !== "qualified"));

  const mismatched = {
    ...allQualificationsAttestation,
    qualifiedCapabilities: ["incomeSearchProviderHealth"],
    evidenceReferences: allQualificationsAttestation.evidenceReferences.filter(
      (item) => item.qualification === "incomeSearchProviderHealth"
    ),
  };
  const mismatchedResult = assessIncomeOperatorReadiness(allRequiredTools, allQualifications, mismatched);
  assert.equal(mismatchedResult.capabilities.find((item) => item.id === "opportunity_discovery")?.status, "qualified");
  assert.equal(mismatchedResult.capabilities.find((item) => item.id === "official_source_verification")?.status, "wired_unqualified");
});

test("qualification flags without a verified attestation cannot promote wired tools", () => {
  const result = assessIncomeOperatorReadiness(
    allRequiredTools,
    allQualifications,
    {
      status: "rejected",
      issuerId: null,
      signingKeyId: null,
      issuedAt: null,
      expiresAt: null,
      qualifiedCapabilities: [],
      evidenceReferences: [],
    },
  );
  assert.equal(result.incomeWorkflowReady, false);
  assert.ok(result.capabilities.every((item) => item.status !== "qualified"));
});
