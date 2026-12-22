import { ToolRegistry } from "./tool_registry.ts";

type ServiceDiscoveryInput = { ownerName: string; targetMarket: string };
type ServiceOffer = {
  id: string;
  title: string;
  description: string;
  capabilityTools: string[];
  evidenceLevel: "implemented_tool_capability";
  deliveryBoundary: string;
  listingStatus: "draft_for_owner_review";
  ownerApprovalRequired: string[];
};
type ServiceDiscoveryOutput = {
  owner: string;
  executionOperator: "JARVIS";
  capabilityAssessmentBasis: "verified_registered_jarvis_tools_not_owner_qualifications";
  platformDisclosurePolicy: "follow_platform_identity_and_ai_assistance_rules";
  market: string;
  assessedAt: string;
  offers: ServiceOffer[];
  notYetSellable: string[];
  operatingBoundary: string;
};

const SERVICE_BLUEPRINTS: Array<{
  id: string; title: string; description: string; requiredTools: string[]; keywords: string[];
  boundary: string; approvals: string[];
}> = [
  {
    id: "research-briefs",
    title: "Source-backed web research briefs",
    description: "Research a defined topic, organize public-source findings, and prepare a concise evidence-linked brief.",
    requiredTools: ["research.run"],
    keywords: ["research", "web", "internet", "sources", "report"],
    boundary: "Current implementation retrieves and validates public search findings; a human must review source quality and produce or approve the final client deliverable.",
    approvals: ["Confirm scope, source requirements, price and deadline.", "Review the finished brief before client delivery."],
  },
  {
    id: "research-comparisons",
    title: "Evidence-based option comparisons",
    description: "Compare several products, services or approaches using separately sourced evidence groups.",
    requiredTools: ["research.compare"],
    keywords: ["compare", "comparison", "research", "analysis"],
    boundary: "Comparison evidence is search-derived and may be incomplete; claims and recommendations require review.",
    approvals: ["Approve comparison criteria and sources.", "Review claims before delivery."],
  },
  {
    id: "business-lead-generation",
    title: "Source-linked business lead research",
    description: "Research target companies and publicly listed business contacts, capture explicitly published decision-maker names and roles, and produce a source-linked Google Sheet with a CSV export.",
    requiredTools: [
      "business.research.deliver", "google.sheets.create", "google.sheets.write", "google.sheets.share",
      "owner.session.verify", "income.delegation.policy.read",
      "artifacts.create", "artifacts.validate", "marketplace.deliverables.submit",
    ],
    keywords: ["lead generation", "business research", "prospecting", "companies", "contacts"],
    boundary: "JARVIS gathers public-source candidates and can create a short-lived downloadable CSV. Relevance scores are term-overlap indicators, not proof of fit; all contacts and company identities remain unverified until reviewed. No outreach, scraping behind login, or personal contact inference.",
    approvals: ["Confirm the client's exact lead criteria, permitted contact fields and deadline.", "Review the completed source-linked file and approve external delivery."],
  },
  {
    id: "food-calculation",
    title: "Food formulation and process calculations",
    description: "Perform supported food-science calculations with explicit inputs, units and checked results.",
    requiredTools: ["food.calculate"],
    keywords: ["food", "formulation", "ingredient", "nutrition", "calculation"],
    boundary: "Calculations do not establish food safety, regulatory compliance, shelf life or laboratory validation.",
    approvals: ["Confirm input values, units and intended use.", "Review technical conclusions before delivery."],
  },
  {
    id: "freelance-proposals",
    title: "Truthful freelance proposal preparation",
    description: "Prepare truthful proposals for work JARVIS can demonstrably perform, using the owner-owned profile for account identity and only verified owner facts for personal credentials.",
    requiredTools: ["freelance.evaluate", "freelance.proposal.draft"],
    keywords: ["freelance", "proposal", "upwork", "client", "application"],
    boundary: "This prepares drafts only. JARVIS capability is assessed from tested tools and execution evidence, not inferred from the owner’s qualifications. The owner profile remains the account identity; platform identity and AI-assistance disclosure rules must be followed. No client contact, submission or contract acceptance occurs here.",
    approvals: ["Verify the listing and every profile claim.", "Approve any external submission explicitly."],
  },
];

function validateInput(value: unknown): value is ServiceDiscoveryInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 2 &&
    typeof record.ownerName === "string" && record.ownerName.trim().length >= 1 && record.ownerName.length <= 80 &&
    typeof record.targetMarket === "string" && record.targetMarket.trim().length >= 2 && record.targetMarket.length <= 100;
}

export function discoverSellableServiceDrafts(
  input: ServiceDiscoveryInput,
  registeredTools: Array<{ name: string; description: string }>,
): ServiceDiscoveryOutput {
  const names = new Set(registeredTools.map((tool) => tool.name));
  const offers = SERVICE_BLUEPRINTS.filter((blueprint) =>
    blueprint.requiredTools.every((tool) => names.has(tool))
  ).map((blueprint) => ({
    id: blueprint.id,
    title: blueprint.title,
    description: blueprint.description,
    capabilityTools: [...blueprint.requiredTools],
    evidenceLevel: "implemented_tool_capability" as const,
    deliveryBoundary: blueprint.boundary,
    listingStatus: "draft_for_owner_review" as const,
    ownerApprovalRequired: [...blueprint.approvals],
  }));
  const notYetSellable = [
    "Business lead-generation jobs requiring a Google Sheet are not yet sellable: Google Sheets OAuth, an authenticated owner session and safe client-sharing approval are not connected.",
    "Website and app development: no complete build, deployment and client-delivery toolchain is registered yet.",
    "Automated marketplace publishing, client messaging, contract acceptance and paid-order management are not implemented.",
    "Payment collection, payout reconciliation and withdrawals are not implemented.",
    "A registered tool is evidence of a narrow capability, not proof that JARVIS can independently deliver a complete client project.",
  ];
  return {
    owner: input.ownerName.trim(),
    executionOperator: "JARVIS",
    capabilityAssessmentBasis: "verified_registered_jarvis_tools_not_owner_qualifications",
    platformDisclosurePolicy: "follow_platform_identity_and_ai_assistance_rules",
    market: input.targetMarket.trim(),
    assessedAt: new Date().toISOString(),
    offers,
    notYetSellable,
    operatingBoundary: "Draft service discovery only. No listing is published, no client is contacted, no contract is accepted and no money is moved. Owner review and explicit approval are required for external business actions.",
  };
}

export function registerServiceBusinessTools(registry: ToolRegistry): void {
  registry.register<ServiceDiscoveryInput, ServiceDiscoveryOutput>({
    name: "business.services.discover",
    version: "1.0.0",
    description: "Identify service packages that are supported by currently registered JARVIS specialist tools and prepare honest marketplace listing drafts. Never publishes listings, contacts clients, accepts contracts or handles money.",
    requiredScopes: [],
    timeoutMs: 1_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateInput,
    execute: async (input) => discoverSellableServiceDrafts(input, registry.list()),
    verify: (input, output) => {
      const expected = discoverSellableServiceDrafts(input, registry.list());
      return output.owner === expected.owner &&
        output.executionOperator === "JARVIS" &&
        output.capabilityAssessmentBasis === "verified_registered_jarvis_tools_not_owner_qualifications" &&
        output.platformDisclosurePolicy === "follow_platform_identity_and_ai_assistance_rules" &&
        output.market === expected.market &&
        Number.isFinite(Date.parse(output.assessedAt)) &&
        JSON.stringify(output.offers) === JSON.stringify(expected.offers) &&
        JSON.stringify(output.notYetSellable) === JSON.stringify(expected.notYetSellable) &&
        output.operatingBoundary === expected.operatingBoundary;
    },
  });
}
