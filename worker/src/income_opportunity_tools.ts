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

type IncomeLead = {
  title: string;
  url: string;
  snippet: string;
  channel: IncomeChannel | "other";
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

function safeResults(value: unknown): IncomeLead[] {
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
      output.push({
        title,
        url: url.href,
        snippet: typeof item.snippet === "string" ? item.snippet.replace(/\s+/g, " ").trim().slice(0, 600) : "",
        channel: classifyLead(url),
      });
      if (output.length >= 8) break;
    } catch { /* Ignore malformed result URLs. */ }
  }
  return output;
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
      return {
        query,
        country: input.country.trim(),
        checkedAt: new Date().toISOString(),
        verification: "candidate_unverified",
        capabilitySummary,
        results: safeResults(result),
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
          return url.protocol === "https:" && !url.username && !url.password &&
            typeof lead.title === "string" && lead.title.length <= 240 &&
            typeof lead.snippet === "string" && lead.snippet.length <= 600 &&
            lead.channel === classifyLead(url);
        } catch { return false; }
      }) &&
      output.limitations.length === 4,
  });
}
