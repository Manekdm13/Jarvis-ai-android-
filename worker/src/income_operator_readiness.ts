import { ToolRegistry } from "./tool_registry.ts";

export type IncomeOperatorQualificationKey =
  | "incomeSearchProviderHealth"
  | "incomeSourceReaderQualified"
  | "businessResearchDeliveryQualified"
  | "googleSheetsIntegrationQualified"
  | "ownerAuthenticationQualified"
  | "marketplaceOAuthScopesQualified"
  | "serviceListingPublishingQualified"
  | "ownerDelegationPolicyQualified"
  | "dedicatedHostAttested"
  | "artifactDeliveryQualified"
  | "payoutAdapterQualified"
  | "payoutDestinationVerified"
  | "androidInstallerQualified"
  | "fiverrApiScopesQualified";

export type IncomeOperatorQualificationEvidence =
  Partial<Record<IncomeOperatorQualificationKey, true>>;

export type IncomeOperatorCapability = {
  id: string;
  label: string;
  status: "missing" | "wired_unqualified" | "qualified";
  missingTools: string[];
  qualificationRequired: IncomeOperatorQualificationKey;
};

export type IncomeOperatorReadiness = {
  checkedAt: string;
  incomeWorkflowReady: boolean;
  businessResearchReady: boolean;
  appInstallationReady: boolean;
  endToEndOperatorReady: boolean;
  capabilities: IncomeOperatorCapability[];
  limitations: string[];
};

const REQUIREMENTS: Array<{
  id: string;
  label: string;
  requiredTools: string[];
  qualification: IncomeOperatorQualificationKey;
  incomeCritical: boolean;
}> = [
  {
    id: "opportunity_discovery",
    label: "Global opportunity discovery",
    requiredTools: ["income.opportunities.discover"],
    qualification: "incomeSearchProviderHealth",
    incomeCritical: true,
  },
  {
    id: "official_source_verification",
    label: "Read and verify official eligibility, fees, terms and payout pages",
    requiredTools: ["income.opportunities.verify.sources"],
    qualification: "incomeSourceReaderQualified",
    incomeCritical: true,
  },
  {
    id: "business_research_delivery",
    label: "Research business websites, extract public business contacts and create source-linked CSV deliverables",
    requiredTools: ["business.research.deliver"],
    qualification: "businessResearchDeliveryQualified",
    incomeCritical: true,
  },
  {
    id: "google_sheets_delivery",
    label: "Create and populate client-required Google Sheets and provide controlled sharing",
    requiredTools: ["google.sheets.create", "google.sheets.write", "google.sheets.share"],
    qualification: "googleSheetsIntegrationQualified",
    incomeCritical: true,
  },
  {
    id: "owner_authenticated_session",
    label: "Verify an authenticated owner principal before account connections or privileged external actions",
    requiredTools: ["owner.session.verify"],
    qualification: "ownerAuthenticationQualified",
    incomeCritical: true,
  },
  {
    id: "marketplace_access",
    label: "Official marketplace authorization, job access and proposal/contract actions",
    requiredTools: [
      "marketplace.upwork.oauth.status",
      "marketplace.upwork.jobs.search",
      "marketplace.upwork.proposals.submit",
      "marketplace.upwork.contracts.read",
      "marketplace.upwork.contracts.accept",
    ],
    qualification: "marketplaceOAuthScopesQualified",
    incomeCritical: true,
  },
  {
    id: "fiverr_official_api",
    label: "Approved Fiverr OAuth API with separately scoped seller, inbox and order access",
    requiredTools: [
      "marketplace.fiverr.oauth.status",
      "marketplace.fiverr.seller.profile.read",
      "marketplace.fiverr.inbox.read",
      "marketplace.fiverr.inbox.message.send",
      "marketplace.fiverr.orders.read",
      "marketplace.fiverr.gigs.read",
    ],
    qualification: "fiverrApiScopesQualified",
    incomeCritical: false,
  },
  {
    id: "owner_profile_service_listings",
    label: "Publish verified JARVIS service offers under the owner-owned profile where platform rules permit",
    requiredTools: ["marketplace.services.listings.publish"],
    qualification: "serviceListingPublishingQualified",
    incomeCritical: true,
  },
  {
    id: "owner_delegation_policy",
    label: "Owner-defined work categories, limits, approvals and stop conditions",
    requiredTools: ["income.delegation.policy.read"],
    qualification: "ownerDelegationPolicyQualified",
    incomeCritical: true,
  },
  {
    id: "dedicated_work_executor",
    label: "Attested isolated work execution",
    requiredTools: ["firecracker.task.execute", "firecracker.task.attestation.read"],
    qualification: "dedicatedHostAttested",
    incomeCritical: true,
  },
  {
    id: "artifact_quality_and_delivery",
    label: "Create, quality-check and deliver contract artifacts",
    requiredTools: [
      "artifacts.create",
      "artifacts.validate",
      "marketplace.deliverables.submit",
    ],
    qualification: "artifactDeliveryQualified",
    incomeCritical: true,
  },
  {
    id: "earnings_and_payout_tracking",
    label: "Read contract earnings and payout status",
    requiredTools: ["marketplace.earnings.read", "marketplace.payouts.read"],
    qualification: "payoutAdapterQualified",
    incomeCritical: true,
  },
  {
    id: "user_payout_destination",
    label: "Verify a user-owned payout destination through a secure provider flow",
    requiredTools: ["payout.destination.verify"],
    qualification: "payoutDestinationVerified",
    incomeCritical: true,
  },
  {
    id: "android_app_installation",
    label: "Install apps through Android's user-approved package installer",
    requiredTools: ["android.apps.install"],
    qualification: "androidInstallerQualified",
    incomeCritical: false,
  },
];

/**
 * A tool name alone is not proof of a working integration. Production readiness
 * also requires independently supplied qualification evidence. The live Worker
 * currently supplies no such evidence, so it cannot claim production readiness.
 */
export function assessIncomeOperatorReadiness(
  availableToolNames: string[],
  evidence: IncomeOperatorQualificationEvidence = {},
): IncomeOperatorReadiness {
  const available = new Set(availableToolNames);
  const capabilities = REQUIREMENTS.map((requirement): IncomeOperatorCapability => {
    const missingTools = requirement.requiredTools.filter((name) => !available.has(name));
    const qualified = missingTools.length === 0 && evidence[requirement.qualification] === true;
    return {
      id: requirement.id,
      label: requirement.label,
      status: missingTools.length > 0 ? "missing" : qualified ? "qualified" : "wired_unqualified",
      missingTools,
      qualificationRequired: requirement.qualification,
    };
  });
  const incomeWorkflowReady = capabilities
    .filter((capability) => REQUIREMENTS.find((item) => item.id === capability.id)?.incomeCritical)
    .every((capability) => capability.status === "qualified");
  const businessResearchReady = ["business_research_delivery", "google_sheets_delivery", "owner_authenticated_session"]
    .every((id) => capabilities.find((capability) => capability.id === id)?.status === "qualified");
  const appInstallationReady = capabilities.find((capability) =>
    capability.id === "android_app_installation")?.status === "qualified";
  return {
    checkedAt: new Date().toISOString(),
    incomeWorkflowReady,
    businessResearchReady,
    appInstallationReady,
    endToEndOperatorReady: incomeWorkflowReady && appInstallationReady,
    capabilities,
    limitations: [
      "A registered tool is only wiring evidence; production readiness requires independent live qualification of credentials, permissions, provider health and postconditions.",
      "The official-source reader extracts bounded public-page text from known provider domains, but content remains unverified until independently checked for authority, freshness, country eligibility, fees, payout methods and terms.",
      "Service offers are drafts only until an authorized platform adapter can publish capability-backed listings under the owner-owned profile where AI-assisted service providers are permitted.",
      "Marketplace actions must use an official, authorized API/MCP integration and obey provider terms. Do not scrape pages or automate prohibited UI interactions.",
      "Business research currently produces private source-linked CSV artifacts, not Google Sheets; client sharing remains disabled until Google Sheets and owner authentication are independently qualified.",
      "Fiverr API access requires an approved confidential OAuth client and user consent with PKCE; there is no self-service client registration. Current documented seller Gig endpoints are read-only, so publishing a Gig, accepting orders, submitting deliveries and reading payouts require separately verified supported routes.",
      "A contract must be active and its scope, budget, acceptance criteria and deadline must be authorized before work begins.",
      "Only earnings paid by the marketplace may be routed to the user's verified payout destination. JARVIS must never initiate third-party transfers or ask for bank credentials in chat.",
      "App installation must use Android's package installer and preserve OS confirmation and per-source install permission prompts.",
      "No capability is considered production-qualified merely because a unit test, mock adapter or GitHub Actions run passed.",
    ],
  };
}

export function registerIncomeOperatorReadinessTool(registry: ToolRegistry): void {
  registry.register<Record<string, never>, IncomeOperatorReadiness>({
    name: "income.operator.readiness",
    version: "1.0.0",
    description: "Report whether JARVIS is actually qualified to discover, verify, apply for, execute, deliver and receive earnings from work. Distinguishes registered tool wiring from independent production qualification; never claims readiness from mocks or CI alone.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: (value: unknown): value is Record<string, never> => Boolean(value && typeof value === "object" &&
      !Array.isArray(value) && Object.keys(value).length === 0),
    execute: async (_input) => assessIncomeOperatorReadiness(registry.list().map((tool) => tool.name)),
    verify: (_input, output) =>
      Number.isFinite(Date.parse(output.checkedAt)) &&
      output.capabilities.length === REQUIREMENTS.length &&
      output.businessResearchReady === ["business_research_delivery", "google_sheets_delivery", "owner_authenticated_session"]
        .every((id) => output.capabilities.find((capability) => capability.id === id)?.status === "qualified") &&
      output.incomeWorkflowReady === output.capabilities
        .filter((capability) => REQUIREMENTS.find((item) => item.id === capability.id)?.incomeCritical)
        .every((capability) => capability.status === "qualified") &&
      output.appInstallationReady === (output.capabilities.find((capability) =>
        capability.id === "android_app_installation")?.status === "qualified") &&
      output.endToEndOperatorReady === (output.incomeWorkflowReady && output.appInstallationReady) &&
      output.capabilities.every((capability) =>
        ["missing", "wired_unqualified", "qualified"].includes(capability.status) &&
        (capability.status === "missing" ? capability.missingTools.length > 0 : capability.missingTools.length === 0)) &&
      output.limitations.length === 10,
  });
}
