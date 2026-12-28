import { ToolRegistry } from "./tool_registry.ts";

export const INCOME_OPERATOR_QUALIFICATION_KEYS = [
  "incomeSearchProviderHealth",
  "incomeSourceReaderQualified",
  "marketplaceOAuthScopesQualified",
  "serviceListingPublishingQualified",
  "businessResearchDeliveryQualified",
  "googleSheetsIntegrationQualified",
  "ownerAuthenticationQualified",
  "ownerDelegationPolicyQualified",
  "dedicatedHostAttested",
  "artifactDeliveryQualified",
  "writingArtifactDeliveryQualified",
  "payoutAdapterQualified",
  "payoutDestinationVerified",
  "androidInstallerQualified",
  "fiverrApiScopesQualified",
  "peoplePerHourMarketplaceQualified",
  "peoplePerHourEarningsQualified",
] as const;

export type IncomeOperatorQualificationKey = typeof INCOME_OPERATOR_QUALIFICATION_KEYS[number];
export type IncomeOperatorQualificationEvidence =
  Partial<Record<IncomeOperatorQualificationKey, true>>;

export type IncomeOperatorQualificationAttestationSummary = {
  status: "not_configured" | "rejected" | "verified";
  issuerId: string | null;
  signingKeyId: string | null;
  issuedAt: string | null;
  expiresAt: string | null;
  qualifiedCapabilities: IncomeOperatorQualificationKey[];
  evidenceReferences: Array<{
    qualification: IncomeOperatorQualificationKey;
    evidenceId: string;
    evidenceSha256: string;
    qualifiedAt: string;
  }>;
};

export type IncomeOperatorQualificationAttestationLoad = {
  evidence: IncomeOperatorQualificationEvidence;
  attestation: IncomeOperatorQualificationAttestationSummary;
};

const NO_ATTESTATION: IncomeOperatorQualificationAttestationSummary = {
  status: "not_configured",
  issuerId: null,
  signingKeyId: null,
  issuedAt: null,
  expiresAt: null,
  qualifiedCapabilities: [],
  evidenceReferences: [],
};

export type IncomeOperatorCapability = {
  id: string;
  label: string;
  status: "missing" | "wired_unqualified" | "qualified";
  missingTools: string[];
  qualificationRequired: IncomeOperatorQualificationKey;
};

export type IncomeOperatorCapabilitySummary = {
  attestationStatus: "not_configured" | "rejected" | "verified";
  issuedAt: string | null;
  expiresAt: string | null;
  qualified: string[];
  wiredUnqualified: string[];
  missing: string[];
};

export type IncomeOperatorReadiness = {
  checkedAt: string;
  incomeWorkflowReady: boolean;
  businessResearchCsvReady: boolean;
  businessResearchReady: boolean;
  appInstallationReady: boolean;
  endToEndOperatorReady: boolean;
  capabilities: IncomeOperatorCapability[];
  limitations: string[];
  qualificationAttestation: IncomeOperatorQualificationAttestationSummary;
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
    label: "Read official eligibility, fees, terms and payout pages; retain human verification gate",
    requiredTools: ["income.opportunities.verify.sources"],
    qualification: "incomeSourceReaderQualified",
    incomeCritical: true,
  },
  {
    id: "marketplace_access",
    label: "Official marketplace authorization, job access and proposal/contract actions",
    requiredTools: [
      "marketplace.peopleperhour.account.status",
      "marketplace.peopleperhour.projects.search",
      "marketplace.peopleperhour.projects.recommended",
      "marketplace.peopleperhour.projects.read",
      "marketplace.peopleperhour.proposals.submit",
      "marketplace.peopleperhour.proposals.list",
      "marketplace.peopleperhour.workstreams.list",
      "marketplace.peopleperhour.workstreams.read",
    ],
    qualification: "peoplePerHourMarketplaceQualified",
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
    // An owner-owned service listing is an alternative acquisition channel, not a prerequisite for fulfilling an already-authorized contract.
    incomeCritical: false,
  },
  {
    id: "business_research_delivery",
    label: "Research business websites, extract public business contacts and create a source-linked CSV deliverable",
    requiredTools: ["business.research.deliver"],
    qualification: "businessResearchDeliveryQualified",
    incomeCritical: true,
  },
  {
    id: "google_sheets_delivery",
    label: "Create and populate the client-required Google Sheet, then provide a shareable deliverable",
    requiredTools: ["google.sheets.create", "google.sheets.write", "google.sheets.share"],
    qualification: "googleSheetsIntegrationQualified",
    // Google Sheets is an optional deliverable format; a qualified CSV workflow must not depend on it.
    incomeCritical: false,
  },
  {
    id: "owner_authenticated_session",
    label: "Verify an authenticated owner principal before any account connection or privileged external action",
    requiredTools: ["owner.session.verify"],
    qualification: "ownerAuthenticationQualified",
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
    label: "Create source-linked research CSVs, validate them and deliver the exact artifact through an active PeoplePerHour WorkStream",
    requiredTools: [
      "business.research.deliver",
      "marketplace.peopleperhour.deliverables.submit",
    ],
    qualification: "artifactDeliveryQualified",
    incomeCritical: true,
  },
  {
    id: "writing_artifact_delivery",
    label: "Create structurally checked JARVIS-authored TXT writing deliverables and deliver the exact artifact through an active PeoplePerHour WorkStream",
    requiredTools: [
      "income.writing.artifact.create",
      "marketplace.peopleperhour.deliverables.submit",
    ],
    qualification: "writingArtifactDeliveryQualified",
    incomeCritical: true,
  },
  {
    id: "earnings_and_payout_tracking",
    label: "Read PeoplePerHour invoice earnings and platform balances, and raise owner-approved completion invoices",
    requiredTools: [
      "marketplace.peopleperhour.earnings.read",
      "marketplace.peopleperhour.invoices.read",
      "marketplace.peopleperhour.invoices.create",
    ],
    qualification: "peoplePerHourEarningsQualified",
    incomeCritical: true,
  },
  {
    id: "payout_adapter",
    label: "Provider-supported withdrawal adapter: inspect payout options, submit an owner-approved withdrawal and reconcile its final settlement status",
    requiredTools: [
      "payout.adapter.destination.read",
      "payout.adapter.withdrawal.submit",
      "payout.adapter.withdrawal.read",
    ],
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
 * also requires a short-lived independent attestation verified by the pinned key.
 * With no valid attestation configured, every wired capability remains unqualified.
 */
export function assessIncomeOperatorReadiness(
  availableToolNames: string[],
  evidence: IncomeOperatorQualificationEvidence = {},
  qualificationAttestation: IncomeOperatorQualificationAttestationSummary = NO_ATTESTATION,
): IncomeOperatorReadiness {
  const checkedAt = new Date().toISOString();
  const attestationValid = validQualificationAttestationSummary(qualificationAttestation, checkedAt);
  const attestedKeys = new Set(
    attestationValid ? qualificationAttestation.qualifiedCapabilities : [],
  );
  const available = new Set(availableToolNames);
  const capabilities = REQUIREMENTS.map((requirement): IncomeOperatorCapability => {
    const missingTools = requirement.requiredTools.filter((name) => !available.has(name));
    const qualified = missingTools.length === 0 &&
      attestationValid &&
      attestedKeys.has(requirement.qualification) &&
      evidence[requirement.qualification] === true;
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
  const businessResearchCsvReady =
    capabilities.find((capability) => capability.id === "business_research_delivery")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "owner_authenticated_session")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "owner_delegation_policy")?.status === "qualified";
  const businessResearchReady =
    capabilities.find((capability) => capability.id === "business_research_delivery")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "google_sheets_delivery")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "owner_authenticated_session")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "artifact_quality_and_delivery")?.status === "qualified" &&
    capabilities.find((capability) => capability.id === "owner_delegation_policy")?.status === "qualified";
  const appInstallationReady = capabilities.find((capability) =>
    capability.id === "android_app_installation")?.status === "qualified";
  return {
    checkedAt,
    incomeWorkflowReady,
    businessResearchCsvReady,
    businessResearchReady,
    appInstallationReady,
    // App installation is a separate phone capability, not a prerequisite for earning-work execution.
    endToEndOperatorReady: incomeWorkflowReady,
    capabilities,
    qualificationAttestation,
    limitations: [
      "A registered tool is only wiring evidence; production readiness requires independent live qualification of credentials, permissions, provider health and postconditions. PeoplePerHour sandbox responses and synthetic provider records never qualify live execution.",
      "The official-source tool reads same-provider public pages and returns excerpts as evidence candidates only; it does not establish legal authority, completeness, freshness or eligibility.",
      "Business research outputs are source-linked candidates, not independently verified businesses or permission to contact them; a human must review the data and applicable outreach rules. The current Worker produces an import-ready CSV, not a Google Sheet, until an authorized Sheets integration is connected.",
      "Service offers remain drafts until an authorized platform adapter can publish capability-backed listings under the owner-owned profile where AI-assisted service providers are permitted.",
      "The current chat endpoint is rate-limited but does not establish an authenticated owner principal; account linking, external sharing and privileged marketplace actions must remain disabled until owner authentication and per-action approvals are qualified.",
      "PeoplePerHour live operation requires a member API key provisioned as a Worker secret; the key can act as the account. Sandbox records are simulated and never qualify live income execution. Proposal and invoice creation are exact-action device-credential approvals; ambiguous POST outcomes must be reconciled with the existing idempotency key before another attempt.",
      "Fiverr API access requires an approved confidential OAuth client and user consent with PKCE; there is no self-service client registration. Current documented seller Gig endpoints are read-only, so publishing a Gig, accepting orders, submitting deliveries and reading payouts require separately verified supported routes.",
      "A contract must be active and its scope, budget, acceptance criteria and deadline must be authorized before work begins.",
      "Invoice totals and platform balances are not proof of cleared or withdrawable earnings. End-to-end readiness requires a separately qualified provider payout adapter that can inspect options, submit only owner-approved withdrawals and reconcile final settlement, plus independent verification of the user-owned destination.",
      "PeoplePerHour identifies Pakistan as a slow-to-pay country for international bank transfers; disclose possible multi-day or multi-week delays and applicable intermediary fees. Its published v3 API documents no freelancer withdrawal or withdrawal-destination verification route, so payout setup and any withdrawal must remain in the owner-controlled provider interface until a separately supported and independently qualified route exists.",
      "Only earnings paid by the marketplace may be routed to the user's verified payout destination. JARVIS must never initiate third-party transfers or ask for bank credentials in chat.",
      "App installation must use Android's package installer and preserve OS confirmation and per-source install permission prompts.",
      "No capability is considered production-qualified merely because a unit test, mock adapter or GitHub Actions run passed.",
      "Qualification evidence is accepted only from a short-lived signed attestation verified with the independently pinned P-256 public key; absent or rejected attestations leave wired tools unqualified.",
    ],
  };
}

/** Only capabilities whose complete tool set and signed evidence pass readiness may be treated as available execution ability. */
export function qualifiedIncomeCapabilityLabels(
  availableToolNames: string[],
  evidence: IncomeOperatorQualificationEvidence,
  attestation: IncomeOperatorQualificationAttestationSummary,
): IncomeOperatorCapabilitySummary {
  const readiness = assessIncomeOperatorReadiness(availableToolNames, evidence, attestation);
  return {
    attestationStatus: readiness.qualificationAttestation.status,
    issuedAt: readiness.qualificationAttestation.issuedAt,
    expiresAt: readiness.qualificationAttestation.expiresAt,
    qualified: readiness.capabilities.filter((item) => item.status === "qualified").map((item) => item.label),
    wiredUnqualified: readiness.capabilities.filter((item) => item.status === "wired_unqualified").map((item) => item.label),
    missing: readiness.capabilities.filter((item) => item.status === "missing").map((item) => item.label),
  };
}

export function isValidIncomeOperatorCapabilitySummary(
  value: unknown,
  checkedAt: string,
): value is IncomeOperatorCapabilitySummary {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const summary = value as Record<string, unknown>;
  if (!["not_configured", "rejected", "verified"].includes(String(summary.attestationStatus))) return false;
  if (summary.attestationStatus === "verified") {
    const issuedAt = typeof summary.issuedAt === "string" ? Date.parse(summary.issuedAt) : NaN;
    const expiresAt = typeof summary.expiresAt === "string" ? Date.parse(summary.expiresAt) : NaN;
    const checkedAtMs = Date.parse(checkedAt);
    if (!Number.isFinite(issuedAt) || !Number.isFinite(expiresAt) ||
        !Number.isFinite(checkedAtMs) || issuedAt > checkedAtMs ||
        expiresAt <= checkedAtMs || expiresAt <= issuedAt ||
        expiresAt - issuedAt > 7 * 24 * 60 * 60 * 1000) return false;
  } else if (summary.issuedAt !== null || summary.expiresAt !== null) {
    return false;
  }
  const groups = [summary.qualified, summary.wiredUnqualified, summary.missing];
  if (!groups.every((group) => Array.isArray(group) && group.every((label) =>
    typeof label === "string" && REQUIREMENTS.some((item) => item.label === label)))) return false;
  const flattened = groups.flat() as string[];
  return flattened.length === REQUIREMENTS.length &&
    new Set(flattened).size === REQUIREMENTS.length &&
    (summary.attestationStatus === "verified" || (summary.qualified as string[]).length === 0);
}

function validQualificationAttestationSummary(
  value: unknown,
  checkedAt: string,
): value is IncomeOperatorQualificationAttestationSummary {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const item = value as Record<string, unknown>;
  const status = item.status;
  const keys = item.qualifiedCapabilities;
  const references = item.evidenceReferences;
  if (!Array.isArray(keys) || !Array.isArray(references) ||
      !keys.every((key) => typeof key === "string" &&
        INCOME_OPERATOR_QUALIFICATION_KEYS.includes(key as IncomeOperatorQualificationKey)) ||
      keys.length !== new Set(keys).size) return false;
  if (status === "not_configured" || status === "rejected") {
    return item.issuerId === null && item.signingKeyId === null &&
      item.issuedAt === null && item.expiresAt === null &&
      keys.length === 0 && references.length === 0;
  }
  if (status !== "verified" || typeof item.issuerId !== "string" ||
      !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(item.issuerId) ||
      typeof item.signingKeyId !== "string" ||
      !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(item.signingKeyId) ||
      typeof item.issuedAt !== "string" || typeof item.expiresAt !== "string" ||
      keys.length < 1 || references.length !== keys.length) return false;

  const issuedAt = Date.parse(item.issuedAt);
  const expiresAt = Date.parse(item.expiresAt);
  const checkedAtMs = Date.parse(checkedAt);
  const maxLifetime = 7 * 24 * 60 * 60 * 1000;
  if (!Number.isFinite(issuedAt) || !Number.isFinite(expiresAt) ||
      !Number.isFinite(checkedAtMs) || issuedAt > checkedAtMs ||
      expiresAt <= checkedAtMs || expiresAt <= issuedAt ||
      expiresAt - issuedAt > maxLifetime) return false;

  const seen = new Set<string>();
  return references.every((raw) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return false;
    const reference = raw as Record<string, unknown>;
    const qualification = reference.qualification;
    const qualifiedAt = typeof reference.qualifiedAt === "string"
      ? Date.parse(reference.qualifiedAt) : NaN;
    if (typeof qualification !== "string" || !keys.includes(qualification) ||
        seen.has(qualification) ||
        typeof reference.evidenceId !== "string" ||
        !/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}$/.test(reference.evidenceId) ||
        typeof reference.evidenceSha256 !== "string" ||
        !/^[a-f0-9]{64}$/.test(reference.evidenceSha256) ||
        !Number.isFinite(qualifiedAt) || qualifiedAt > issuedAt ||
        issuedAt - qualifiedAt > maxLifetime) return false;
    seen.add(qualification);
    return true;
  }) && seen.size === keys.length;
}

export function registerIncomeOperatorReadinessTool(
  registry: ToolRegistry,
  loadQualification: () => Promise<IncomeOperatorQualificationAttestationLoad> = async () => ({
    evidence: {},
    attestation: NO_ATTESTATION,
  }),
): void {
  registry.register<Record<string, never>, IncomeOperatorReadiness>({
    name: "income.operator.readiness",
    version: "1.0.0",
    description: "Report whether JARVIS is actually qualified to discover, verify, apply for, execute, deliver and receive earnings from work. Distinguishes registered tool wiring from independent production qualification; never claims readiness from mocks or CI alone.",
    requiredScopes: [],
    timeoutMs: 5_000,
    idempotent: true,
    maxAttempts: 1,
    validate: (value: unknown): value is Record<string, never> => Boolean(value && typeof value === "object" &&
      !Array.isArray(value) && Object.keys(value).length === 0),
    execute: async (_input) => {
      let qualification: IncomeOperatorQualificationAttestationLoad = {
        evidence: {},
        attestation: { ...NO_ATTESTATION },
      };
      try {
        qualification = await loadQualification();
      } catch {
        qualification = {
          evidence: {},
          attestation: { ...NO_ATTESTATION, status: "rejected" },
        };
      }
      return assessIncomeOperatorReadiness(
        registry.list().map((tool) => tool.name),
        qualification.evidence,
        qualification.attestation,
      );
    },
    verify: (_input, output) =>
      Number.isFinite(Date.parse(output.checkedAt)) &&
      output.capabilities.length === REQUIREMENTS.length &&
      output.incomeWorkflowReady === output.capabilities
        .filter((capability) => REQUIREMENTS.find((item) => item.id === capability.id)?.incomeCritical)
        .every((capability) => capability.status === "qualified") &&
      output.businessResearchCsvReady === (
        output.capabilities.find((capability) => capability.id === "business_research_delivery")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "owner_authenticated_session")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "owner_delegation_policy")?.status === "qualified"
      ) &&
      output.businessResearchReady === (
        output.capabilities.find((capability) => capability.id === "business_research_delivery")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "google_sheets_delivery")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "owner_authenticated_session")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "artifact_quality_and_delivery")?.status === "qualified" &&
        output.capabilities.find((capability) => capability.id === "owner_delegation_policy")?.status === "qualified"
      ) &&
      output.appInstallationReady === (output.capabilities.find((capability) =>
        capability.id === "android_app_installation")?.status === "qualified") &&
      output.endToEndOperatorReady === output.incomeWorkflowReady &&
      output.capabilities.every((capability) =>
        ["missing", "wired_unqualified", "qualified"].includes(capability.status) &&
        (capability.status === "missing" ? capability.missingTools.length > 0 : capability.missingTools.length === 0)) &&
      output.limitations.length === 14 &&
      validQualificationAttestationSummary(output.qualificationAttestation, output.checkedAt) &&
      (output.qualificationAttestation.status === "verified" ||
        output.capabilities.every((capability) => capability.status !== "qualified")),
  });
}
