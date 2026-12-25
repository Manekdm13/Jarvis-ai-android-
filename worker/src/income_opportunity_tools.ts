import { ToolRegistry } from "./tool_registry.ts";
import {
  isValidIncomeOperatorCapabilitySummary,
  qualifiedIncomeCapabilityLabels,
  type IncomeOperatorCapabilitySummary,
  type IncomeOperatorQualificationAttestationLoad,
} from "./income_operator_readiness.ts";

export type IncomeChannel =
  | "freelance"
  | "remote_employment"
  | "microtasks"
  | "creator_monetization"
  | "google_programs"
  | "local_services";

type IncomeDiscoveryInput = { country: string; channels: IncomeChannel[] };

type IncomeLeadAssessment = {
  status: "owner_requirement_review" | "insufficient_listing_details" |
    "self_improvement_candidate" | "candidate_capability_match_requires_test";
  capabilityMatches: Array<{
    id: string;
    label: string;
    registeredTools: string[];
    missingTools: string[];
    qualification: "qualified" | "wired_unqualified" | "missing";
    missingQualifications: string[];
  }>;
  capabilityGaps: string[];
  ownerRequirements: string[];
  globalExecutionBlockers: string[];
  selfImprovementPotential: boolean;
  recommendedNextStep:
    | "owner_review_required"
    | "verify_full_listing_before_fit"
    | "send_gap_to_three_engine_evaluator"
    | "run_practical_task_test_before_commitment";
  evidenceBasis: "title_and_search_snippet_only";
};

type IncomeLead = {
  title: string;
  url: string;
  snippet: string;
  channel: IncomeChannel | "other";
  operatorAssessment: IncomeLeadAssessment;
};

type IncomeDiscoveryOutput = {
  query: string;
  country: string;
  checkedAt: string;
  verification: "candidate_unverified";
  capabilitySummary: IncomeOperatorCapabilitySummary;
  results: IncomeLead[];
  limitations: string[];
};

type SearchHandler = (query: string, signal: AbortSignal) => Promise<{
  query: string;
  results: Array<{ title: string; url: string; snippet: string }>;
}>;

const CHANNELS: IncomeChannel[] = [
  "freelance", "remote_employment", "microtasks",
  "creator_monetization", "google_programs", "local_services",
];


const CAPABILITY_MATCH_RULES: Array<{
  id: string;
  label: string;
  terms: RegExp;
  tools: string[];
  qualificationLabels: string[];
}> = [
  {
    id: "business_research",
    label: "Source-linked business research and lead-list production",
    terms: /\b(?:business lead|lead generation|prospect list|company contact research|business directory|supplier research|company list)\b/i,
    tools: ["business.research.deliver"],
    qualificationLabels: [
      "Research business websites, extract public business contacts and create a source-linked CSV deliverable",
      "Create source-linked research CSVs, validate them and deliver the exact artifact through an active PeoplePerHour WorkStream",
    ],
  },
  {
    id: "writing_deliverables",
    label: "Writing and client-ready document production",
    terms: /\b(?:content writing|copywriting|blog post|article writing|proofread(?:ing)?|edit(?:ing)?|write a report|research brief|technical writing)\b/i,
    tools: ["income.writing.artifact.create"],
    qualificationLabels: [
      "Create structurally checked JARVIS-authored TXT writing deliverables and deliver the exact artifact through an active PeoplePerHour WorkStream",
    ],
  },
  {
    id: "proposal_drafting",
    label: "Truthful freelance proposal drafting",
    terms: /\b(?:freelance proposal|project proposal|proposal writing|bid writing)\b/i,
    tools: ["freelance.proposal.draft"],
    qualificationLabels: [],
  },
  {
    id: "web_research",
    label: "Public web research and source comparison",
    terms: /\b(?:web research|online research|internet research|market research|product research|desk research|competitor research)\b/i,
    tools: ["web.search", "research.run", "research.compare"],
    qualificationLabels: [],
  },
  {
    id: "spreadsheet_delivery",
    label: "Spreadsheet and Google Sheets delivery",
    terms: /\b(?:spreadsheet|google sheets|excel|xlsx|workbook|pivot table)\b/i,
    tools: ["google.sheets.create", "google.sheets.write", "google.sheets.share"],
    qualificationLabels: [
      "Create and populate the client-required Google Sheet, then provide a shareable deliverable",
    ],
  },
  {
    id: "calculation",
    label: "Deterministic arithmetic and calculation",
    terms: /\b(?:calculations?|arithmetic|financial model|numeric analysis|cost estimate)\b/i,
    tools: ["math.calculate"],
    qualificationLabels: [],
  },
];

const OWNER_REQUIREMENT_PATTERNS: Array<[RegExp, string]> = [
  [/\b(?:licensed?|licen[cs]e|certified|certification|professional registration)\b/i,
    "The listing names a licence, certification or professional registration; the account owner's genuine status must be checked."],
  [/\b(?:degree required|bachelor'?s degree required|master'?s degree required|phd required)\b/i,
    "The listing requires a formal degree; JARVIS cannot substitute its capabilities for the human account holder's qualification."],
  [/\b(?:citizen only|must be a citizen|work authorization required|visa sponsorship unavailable|right to work)\b/i,
    "The listing has a citizenship or work-authorization condition that must be checked for the account owner."],
  [/\b(?:on[- ]site|in[- ]person|physical presence|must be human|human only|native speaker|personal video|voice recording)\b/i,
    "The listing appears to require human presence, identity, speech or judgment; JARVIS must not impersonate a person."],
];

function assessIncomeLeadForJarvis(
  lead: Pick<IncomeLead, "title" | "snippet">,
  registeredToolNames: string[],
  capabilitySummary: IncomeOperatorCapabilitySummary,
): IncomeLeadAssessment {
  const text = (lead.title + " " + lead.snippet).replace(/\s+/g, " ").trim();
  const registered = new Set(registeredToolNames);
  const capabilityMatches = CAPABILITY_MATCH_RULES
    .filter((rule) => rule.terms.test(text))
    .map((rule) => {
      const registeredTools = rule.tools.filter((name) => registered.has(name));
      const missingTools = rule.tools.filter((name) => !registered.has(name));
      const missingQualifications = rule.qualificationLabels.length > 0
        ? rule.qualificationLabels.filter((label) => !capabilitySummary.qualified.includes(label))
        : ["No independent production qualification is defined for this tool set"];
      const qualification = missingTools.length > 0 ? "missing" as const :
        missingQualifications.length > 0 || rule.qualificationLabels.length === 0
          ? "wired_unqualified" as const : "qualified" as const;
      return {
        id: rule.id,
        label: rule.label,
        registeredTools,
        missingTools,
        qualification,
        missingQualifications,
      };
    });
  const ownerRequirements = OWNER_REQUIREMENT_PATTERNS
    .filter(([pattern]) => pattern.test(text))
    .map(([, explanation]) => explanation);
  const capabilityGaps = capabilityMatches
    .filter((match) => match.qualification !== "qualified")
    .map((match) => match.label + (
      match.missingTools.length
        ? " (missing tools: " + match.missingTools.join(", ") + ")"
        : " (registered, but not independently qualified)"
    ));
  if (capabilityMatches.length === 0) {
    capabilityGaps.push(
      "No registered JARVIS execution tool matched the listing text; the three-engine evaluator must map the full brief to a bounded capability gap.",
    );
  }
  const globalExecutionBlockers = [
    ...capabilitySummary.missing,
    ...capabilitySummary.wiredUnqualified,
  ].slice(0, 8);
  const enoughDetails = lead.title.trim().length >= 8 && lead.snippet.trim().length >= 40;
  const selfImprovementPotential = enoughDetails && ownerRequirements.length === 0 &&
    (capabilityGaps.length > 0 || capabilityMatches.length === 0);
  const status: IncomeLeadAssessment["status"] = ownerRequirements.length > 0
    ? "owner_requirement_review"
    : !enoughDetails
      ? "insufficient_listing_details"
      : capabilityGaps.length > 0 || capabilityMatches.length === 0
        ? "self_improvement_candidate"
        : "candidate_capability_match_requires_test";
  const recommendedNextStep: IncomeLeadAssessment["recommendedNextStep"] =
    status === "owner_requirement_review" ? "owner_review_required" :
    status === "insufficient_listing_details" ? "verify_full_listing_before_fit" :
    status === "self_improvement_candidate" ? "send_gap_to_three_engine_evaluator" :
    "run_practical_task_test_before_commitment";
  return {
    status,
    capabilityMatches,
    capabilityGaps,
    ownerRequirements,
    globalExecutionBlockers,
    selfImprovementPotential,
    recommendedNextStep,
    evidenceBasis: "title_and_search_snippet_only",
  };
}

const CHANNEL_GUIDANCE: Record<IncomeChannel, string> = {
  freelance: "freelance projects and client contracts on official marketplace pages",
  remote_employment: "remote entry-level jobs and employer career pages",
  microtasks: "legitimate microtask, data annotation, user research and usability testing platforms",
  creator_monetization: "creator monetization programs, platform eligibility and official payout requirements",
  google_programs: "Google Opinion Rewards, Google AdSense and YouTube Partner Program official country availability and eligibility",
  local_services: "online service opportunities for local businesses and small companies",
};

function validateInput(value: unknown): value is IncomeDiscoveryInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const input = value as Record<string, unknown>;
  return Object.keys(input).length === 2 &&
    typeof input.country === "string" && input.country.trim().length >= 2 && input.country.length <= 80 &&
    Array.isArray(input.channels) && input.channels.length >= 1 && input.channels.length <= CHANNELS.length &&
    input.channels.every((channel) => typeof channel === "string" && CHANNELS.includes(channel as IncomeChannel)) &&
    new Set(input.channels).size === input.channels.length;
}

function classifyLead(url: URL): IncomeLead["channel"] {
  const host = url.hostname.toLowerCase().replace(/^www\./, "");
  if (host === "upwork.com" || host.endsWith(".upwork.com") ||
      host === "freelancer.com" || host.endsWith(".freelancer.com") ||
      host === "fiverr.com" || host.endsWith(".fiverr.com")) return "freelance";
  if (host === "linkedin.com" || host.endsWith(".linkedin.com") ||
      host === "indeed.com" || host.endsWith(".indeed.com") ||
      host === "wellfound.com" || host.endsWith(".wellfound.com") ||
      host === "remoteok.com" || host.endsWith(".remoteok.com") ||
      host === "weworkremotely.com" || host.endsWith(".weworkremotely.com")) return "remote_employment";
  if (["clickworker.com", "toloka.ai", "appen.com", "oneforma.com", "prolific.com",
       "usertesting.com", "dataannotation.tech"].some((domain) => host === domain || host.endsWith("." + domain))) return "microtasks";
  if (host === "google.com" || host.endsWith(".google.com") ||
      host === "youtube.com" || host.endsWith(".youtube.com") ||
      host === "adsense.google.com") return "google_programs";
  if (host === "tiktok.com" || host.endsWith(".tiktok.com") ||
      host === "patreon.com" || host.endsWith(".patreon.com") ||
      host === "ko-fi.com" || host.endsWith(".ko-fi.com")) return "creator_monetization";
  return "other";
}

function safeResults(value: unknown, registeredToolNames: string[], capabilitySummary: IncomeOperatorCapabilitySummary): IncomeLead[] {
  if (!value || typeof value !== "object" || !Array.isArray((value as {results?: unknown}).results)) {
    throw new Error("Income research provider returned an invalid result payload.");
  }
  const output: IncomeLead[] = [];
  const seen = new Set<string>();
  for (const candidate of (value as {results: unknown[]}).results.slice(0, 16)) {
    if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) continue;
    const item = candidate as Record<string, unknown>;
    if (typeof item.title !== "string" || typeof item.url !== "string") continue;
    try {
      const url = new URL(item.url);
      const title = item.title.trim();
      if (url.protocol !== "https:" || url.username || url.password ||
          url.href.length > 2048 || !title || title.length > 240 || seen.has(url.href)) continue;
      seen.add(url.href);
      const snippet = typeof item.snippet === "string"
        ? item.snippet.replace(/\s+/g, " ").trim().slice(0, 600) : "";
      const lead = { title, url: url.href, snippet, channel: classifyLead(url) as IncomeLead["channel"] };
      output.push({
        ...lead,
        operatorAssessment: assessIncomeLeadForJarvis(lead, registeredToolNames, capabilitySummary),
      });
      if (output.length >= 8) break;
    } catch { /* Ignore malformed result URLs. */ }
  }
  return output;
}

export function formatIncomeLeadOperatorAssessment(value: unknown): string[] {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    return ["JARVIS capability assessment unavailable; do not infer fit from the search result."];
  }
  const assessment = value as Record<string, unknown>;
  const allowedStatuses = new Set([
    "owner_requirement_review",
    "insufficient_listing_details",
    "self_improvement_candidate",
    "candidate_capability_match_requires_test",
  ]);
  if (typeof assessment.status !== "string" || !allowedStatuses.has(assessment.status) ||
      assessment.evidenceBasis !== "title_and_search_snippet_only" ||
      !Array.isArray(assessment.capabilityMatches) ||
      !Array.isArray(assessment.capabilityGaps) ||
      !Array.isArray(assessment.ownerRequirements) ||
      !Array.isArray(assessment.globalExecutionBlockers) ||
      typeof assessment.selfImprovementPotential !== "boolean" ||
      typeof assessment.recommendedNextStep !== "string") {
    return ["JARVIS capability assessment malformed; treat this lead as unassessed."];
  }
  const lines = [
    "JARVIS capability assessment: " + assessment.status,
    "Next step: " + assessment.recommendedNextStep,
    "Evidence basis: listing title and search snippet only; this is not a practical test.",
  ];
  for (const raw of assessment.capabilityMatches.slice(0, 6)) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const match = raw as Record<string, unknown>;
    if (typeof match.label !== "string" || typeof match.qualification !== "string") continue;
    lines.push(
      "Capability: " + match.label.slice(0, 180) + " — " + match.qualification
    );
    const missingTools = Array.isArray(match.missingTools)
      ? match.missingTools.filter((item): item is string => typeof item === "string").slice(0, 8)
      : [];
    if (missingTools.length) lines.push("Missing tools: " + missingTools.join(", "));
    const missingQualifications = Array.isArray(match.missingQualifications)
      ? match.missingQualifications.filter((item): item is string => typeof item === "string").slice(0, 4)
      : [];
    if (missingQualifications.length) {
      lines.push("Missing independent qualifications: " + missingQualifications.map(item => item.slice(0, 160)).join("; "));
    }
  }
  const gaps = assessment.capabilityGaps
    .filter((item): item is string => typeof item === "string")
    .slice(0, 6);
  if (gaps.length) lines.push("Capability gaps: " + gaps.map(item => item.slice(0, 200)).join("; "));
  const ownerRequirements = assessment.ownerRequirements
    .filter((item): item is string => typeof item === "string")
    .slice(0, 4);
  if (ownerRequirements.length) {
    lines.push("Owner/human requirements requiring review: " + ownerRequirements.map(item => item.slice(0, 200)).join("; "));
  }
  const blockers = assessment.globalExecutionBlockers
    .filter((item): item is string => typeof item === "string")
    .slice(0, 6);
  if (blockers.length) lines.push("Global execution blockers: " + blockers.map(item => item.slice(0, 160)).join("; "));
  if (assessment.status === "self_improvement_candidate") {
    lines.push("Three-engine handoff candidate: send the exact full listing and bounded missing capability to the evaluator; execution still requires an existing owner-approved mission and qualified isolated host.");
  } else if (assessment.status === "candidate_capability_match_requires_test") {
    lines.push("Do not promise delivery yet: run a representative practical task and independent quality check first.");
  } else if (assessment.status === "owner_requirement_review") {
    lines.push("Stop automatic matching: the human/account-owner requirement must be checked by the owner.");
  } else {
    lines.push("The full listing is needed before capability matching or self-improvement can be assessed.");
  }
  return lines;
}


export function formatIncomeOpportunityLead(value: unknown, index: number): string[] {
  if (!value || typeof value !== "object" || Array.isArray(value)) return [];
  const lead = value as Record<string, unknown>;
  if (typeof lead.title !== "string" || typeof lead.url !== "string") return [];

  let url: string;
  try {
    const target = new URL(lead.url);
    if (target.protocol !== "https:" || target.username || target.password) return [];
    url = target.href.slice(0, 2048);
  } catch {
    return [];
  }

  const position = Number.isSafeInteger(index) && index >= 0 ? index + 1 : 1;
  const channel = typeof lead.channel === "string" && /^[a-z0-9_-]{1,32}$/i.test(lead.channel)
    ? lead.channel.toUpperCase()
    : "LEAD";
  const lines = [
    position + ". " + lead.title.slice(0, 240) + " — UNVERIFIED " + channel,
  ];
  if (typeof lead.snippet === "string" && lead.snippet) {
    lines.push(lead.snippet.slice(0, 420));
  }
  lines.push(url);
  lines.push(...formatIncomeLeadOperatorAssessment(lead.operatorAssessment));
  return lines;
}

function buildQuery(input: IncomeDiscoveryInput, capabilitySummary: IncomeOperatorCapabilitySummary): string {
  const channels = input.channels.map((channel) => CHANNEL_GUIDANCE[channel]).join("; ");
  const qualifiedEvidence = capabilitySummary.qualified.slice(0, 30).join("; ");
  const unqualifiedEvidence = capabilitySummary.wiredUnqualified.slice(0, 30).join("; ");
  const missingEvidence = capabilitySummary.missing.slice(0, 30).join("; ");
  return [
    `Account owner residence: ${input.country.trim()}. Search worldwide and internationally, including remote roles, cross-border freelance work and international clients that accept residents of ${input.country.trim()}, global platforms and locally available services.`,
    "Execution operator: JARVIS. Evaluate opportunities against JARVIS's own independently qualified execution capabilities, not the account owner's education, CV, employment history or personal skill list.",
    "Search for cross-border freelance work and international clients that accept contractors residing in the account owner's country.",
    "For opportunities with a capability gap, include work that JARVIS could safely become capable of through bounded self-improvement, tool development, testing and independent verification before accepting or promising delivery.",
    qualifiedEvidence
      ? `Current independently qualified JARVIS execution capabilities: ${qualifiedEvidence}`
      : "No JARVIS execution capability is currently independently qualified. Do not claim that registered tools are production-ready or that JARVIS can accept or deliver paid work today.",
    unqualifiedEvidence
      ? `Registered but unqualified capabilities; these are self-improvement targets only, not existing execution ability: ${unqualifiedEvidence}`
      : "No registered-but-unqualified capabilities were found.",
    missingEvidence
      ? `Known missing integrations; do not claim they exist: ${missingEvidence}`
      : "No required integration is currently listed as missing.",
    channels,
    "Search for simple and advanced digital tasks, data entry, content writing, product research, spreadsheet work, web research, coding, website/app work, automation, analysis, virtual assistance, remote employment and microtasks as relevant to the verified capabilities and self-improvement potential.",
    "official eligibility application availability payment methods fees scam warnings; countries served; residency restrictions; work authorization; cross-border hiring; payout availability for account owner residence",
  ].join(" ");
}

export function registerIncomeOpportunityTools(
  registry: ToolRegistry,
  search: SearchHandler,
  loadQualification: () => Promise<IncomeOperatorQualificationAttestationLoad> = async () => ({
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
  }),
): void {
  registry.register<IncomeDiscoveryInput, IncomeDiscoveryOutput>({
    name: "income.opportunities.discover",
    version: "1.0.0",
    description: "Income Operator: discover public earning and work leads worldwide based on JARVIS registered capabilities and self-improvement potential, not the account owner’s CV or qualifications. Applicant country is an eligibility and payout filter, never a geographic search restriction. Search leads are unverified; it does not create accounts, apply, publish, accept contracts or move money.",
    requiredScopes: [],
    timeoutMs: 35_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateInput,
    execute: async (input, context) => {
      let qualification: IncomeOperatorQualificationAttestationLoad = {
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
      };
      try {
        qualification = await loadQualification();
      } catch {
        qualification = { ...qualification, attestation: { ...qualification.attestation, status: "rejected" } };
      }
      const capabilitySummary = qualifiedIncomeCapabilityLabels(
        registry.list().map((tool) => tool.name),
        qualification.evidence,
        qualification.attestation,
      );
      const query = buildQuery(input, capabilitySummary);
      const result = await search(query, context.signal);
      const results = safeResults(
        result,
        registry.list().map((tool) => tool.name),
        capabilitySummary,
      );
      return {
        query,
        country: input.country.trim(),
        checkedAt: new Date().toISOString(),
        verification: "candidate_unverified",
        capabilitySummary,
        results,
        limitations: [
          "Search results are leads, not proof that a job, program or client is genuine, active, available in the selected country, or accepting applications.",
          "Verify country eligibility, age requirements, fees, workload, platform terms and supported withdrawal methods on the official provider site before creating an account.",
          "Never pay an upfront recruitment fee, share passwords or one-time codes, or accept work that requires deceptive reviews, fake engagement or account renting.",
          "JARVIS has not created profiles, submitted applications, contacted customers, published advertisements, accepted contracts or moved money.",
        ],
      };
    },
    verify: (input, output) =>
      isValidIncomeOperatorCapabilitySummary(output.capabilitySummary, output.checkedAt) &&
      output.query === buildQuery(input, output.capabilitySummary) &&
      output.country === input.country.trim() &&
      output.verification === "candidate_unverified" &&
      Number.isFinite(Date.parse(output.checkedAt)) &&
      output.results.length <= 8 &&
      output.results.every((lead) => {
        try {
          const url = new URL(lead.url);
          const expectedAssessment = assessIncomeLeadForJarvis(
            lead,
            registry.list().map((tool) => tool.name),
            output.capabilitySummary,
          );
          return url.protocol === "https:" && !url.username && !url.password &&
            typeof lead.title === "string" && lead.title.length <= 240 &&
            typeof lead.snippet === "string" && lead.snippet.length <= 600 &&
            lead.channel === classifyLead(url) &&
            JSON.stringify(lead.operatorAssessment) === JSON.stringify(expectedAssessment);
        } catch { return false; }
      }) &&
      output.limitations.length === 4,
  });
}
