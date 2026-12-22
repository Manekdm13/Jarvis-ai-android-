/**
 * First deterministic, low-risk tool registered for Brain routing.
 * This calculator parses arithmetic directly; it never evaluates source code.
 */
import { ToolRegistry } from "./tool_registry.ts";

type MathInput = { expression: string };
type MathOutput = { expression: string; result: number };

function validateMathInput(value: unknown): value is MathInput {
  return Boolean(value && typeof value === "object" && !Array.isArray(value) &&
    typeof (value as Record<string, unknown>).expression === "string" &&
    ((value as Record<string, unknown>).expression as string).length <= 200);
}

class ArithmeticParser {
  private readonly source: string;
  private offset = 0;
  private tokens = 0;

  constructor(source: string) {
    this.source = source;
  }

  parse(): number {
    const result = this.expression();
    this.skipWhitespace();
    if (this.offset !== this.source.length) throw new Error("Unexpected character in expression.");
    if (!Number.isFinite(result)) throw new Error("Result is outside the finite number range.");
    return result;
  }

  private skipWhitespace(): void {
    while (/\s/.test(this.source[this.offset] || "") && this.offset < this.source.length) this.offset += 1;
  }

  private countToken(): void {
    this.tokens += 1;
    if (this.tokens > 100) throw new Error("Expression is too complex.");
  }

  private consume(character: string): boolean {
    this.skipWhitespace();
    if (this.source[this.offset] !== character) return false;
    this.offset += 1;
    this.countToken();
    return true;
  }

  private expression(): number {
    let value = this.term();
    while (true) {
      if (this.consume("+")) value += this.term();
      else if (this.consume("-")) value -= this.term();
      else return value;
    }
  }

  private term(): number {
    let value = this.factor();
    while (true) {
      if (this.consume("*")) value *= this.factor();
      else if (this.consume("/")) {
        const divisor = this.factor();
        if (divisor === 0) throw new Error("Division by zero is not allowed.");
        value /= divisor;
      } else return value;
    }
  }

  private factor(): number {
    this.skipWhitespace();
    if (this.consume("+")) return this.factor();
    if (this.consume("-")) return -this.factor();
    if (this.consume("(")) {
      const value = this.expression();
      if (!this.consume(")")) throw new Error("Missing closing parenthesis.");
      return value;
    }
    const remaining = this.source.slice(this.offset);
    const match = /^(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?/.exec(remaining);
    if (!match) throw new Error("Expected a number.");
    this.offset += match[0].length;
    this.countToken();
    const value = Number(match[0]);
    if (!Number.isFinite(value)) throw new Error("Number is outside the finite range.");
    return value;
  }
}

export type WebSearchResult = { title: string; url: string; snippet: string };
export type WebSearchOutput = { query: string; results: WebSearchResult[] };
export type WebSearchHandler = (query: string, signal: AbortSignal) => Promise<WebSearchOutput>;

export type ResearchOutput = { query: string; findings: WebSearchResult[]; sourceCount: number };

export type ResearchComparisonOutput = {
  comparisons: Array<{ dimension: string; findings: WebSearchResult[]; sourceCount: number }>;
};

function validateResearchComparisonInput(value: unknown): value is { dimensions: string[] } {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 1 && Array.isArray(record.dimensions) &&
    record.dimensions.length >= 2 && record.dimensions.length <= 4 &&
    record.dimensions.every((item) => typeof item === "string" && item.trim().length >= 2 && item.length <= 180) &&
    new Set(record.dimensions.map((item) => (item as string).trim().toLowerCase())).size === record.dimensions.length;
}

function isSearchEngineHost(hostname: string): boolean {
  const rawHost = hostname.toLowerCase();
  const host = rawHost.endsWith(".") ? rawHost.slice(0, -1) : rawHost;
  const googleHost = host === "google.com" || host.endsWith(".google.com") ||
    host.startsWith("google.") || host.includes(".google.");
  return googleHost || host === "bing.com" || host.endsWith(".bing.com") ||
    host === "search.yahoo.com" || host.endsWith(".search.yahoo.com") ||
    host === "duckduckgo.com" || host.endsWith(".duckduckgo.com") ||
    host === "search.brave.com" || host === "yandex.com" || host === "yandex.ru";
}

function trustedPublicResults(value: unknown): WebSearchResult[] {
  if (!value || typeof value !== "object" || !Array.isArray((value as WebSearchOutput).results)) {
    throw new Error("Research provider returned an invalid result payload.");
  }
  return (value as WebSearchOutput).results.filter((item) => {
    if (!item || typeof item.title !== "string" || typeof item.url !== "string" ||
        typeof item.snippet !== "string") return false;
    try {
      const url = new URL(item.url);
      return url.protocol === "https:" && url.hostname.includes(".") &&
        !url.username && !url.password && !isSearchEngineHost(url.hostname);
    } catch { return false; }
  }).slice(0, 8).map((item) => ({
    title: item.title.slice(0, 240), url: item.url.slice(0, 2048), snippet: item.snippet.slice(0, 600),
  }));
}

function verifyTrustedPublicResults(value: unknown): value is WebSearchOutput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const output = value as Record<string, unknown>;
  if (typeof output.query !== "string" || !Array.isArray(output.results) || output.results.length > 8) return false;
  return output.results.every((item) => {
    if (!item || typeof item !== "object") return false;
    const result = item as Record<string, unknown>;
    if (typeof result.title !== "string" || result.title.length > 240 ||
        typeof result.snippet !== "string" || result.snippet.length > 600 ||
        typeof result.url !== "string" || result.url.length > 2048) return false;
    try {
      const url = new URL(result.url);
      return url.protocol === "https:" && url.hostname.includes(".") &&
        !url.username && !url.password && !isSearchEngineHost(url.hostname);
    } catch { return false; }
  });
}

function validateWebSearchInput(value: unknown): value is { query: string } {
  return Boolean(value && typeof value === "object" && !Array.isArray(value) &&
    typeof (value as Record<string, unknown>).query === "string" &&
    ((value as Record<string, unknown>).query as string).trim().length >= 2 &&
    ((value as Record<string, unknown>).query as string).length <= 300 &&
    Object.keys(value as Record<string, unknown>).every((key) => key === "query"));
}


type FreelanceDiscoveryInput = { country: string };
type FreelanceDiscoveryOutput = {
  query: string; checkedAt: string; verification: "candidate_unverified";
  results: WebSearchResult[]; limitation: string;
};
function validateFreelanceDiscoveryInput(value: unknown): value is FreelanceDiscoveryInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 1 && typeof record.country === "string" &&
    record.country.trim().length >= 2 && record.country.length <= 80;
}
function trustedMarketplaceResults(value: unknown): WebSearchResult[] {
  // Google and other public search providers may surface legitimate project boards,
  // company task portals, and direct client listings beyond two marketplaces.
  // Keep only validated HTTPS result URLs; source legitimacy and automation permission
  // remain unverified until a separate source-specific review is completed.
  return trustedPublicResults(value).slice(0, 8);
}
function jarvisCapabilityContext(registeredTools: Array<{ name: string; description: string }>): string {
  return registeredTools
    .filter((tool) => /^(math|web|research|food|freelance|scholarships|capabilities)\./i.test(tool.name))
    .slice(0, 30)
    .map((tool) => tool.name + ": " + tool.description.replace(/\s+/g, " ").slice(0, 220))
    .join("; ");
}
function buildFreelanceDiscoveryQuery(country: string, registeredTools: Array<{ name: string; description: string }>): string {
  const capabilities = jarvisCapabilityContext(registeredTools);
  return [
    "Search Google-indexed public web pages and other permitted public job sources worldwide; do not restrict discovery to a single freelance marketplace.",
    "Find current paid one-off digital tasks, small fixed-price projects, remote contract work, data/research tasks, AI evaluation or annotation projects, spreadsheet work, document work, writing, and web research.",
    "Prioritize listings open to a worker or account holder residing in " + country.trim() + ", including cross-border remote work. Return the original listing URL, not a search-engine URL.",
    "Execution operator is JARVIS. Match projects to JARVIS's registered tools and demonstrated capabilities, not the account owner's CV, education, employment history or personal skill list.",
    "Also identify projects where JARVIS could safely grow a missing capability through bounded self-improvement, a practical test, and independent verification before making any proposal or delivery promise.",
    capabilities || "No registered specialist tool catalogue was available; do not claim existing skills.",
    "Prefer work that can be completed digitally with JARVIS's existing research, writing, data, coding and analysis tools. Exclude or clearly flag tasks requiring physical presence, personal recordings, identity impersonation, or human-only judgment.",
    "Find the project title, client or platform, budget/rate, deadline, country restrictions, payment method, task requirements, and any stated AI/automation policy. If a fact is absent, leave it unknown.",
    "Never suggest bypassing platform rules, access controls, identity checks, or payment requirements. Search results are leads only; do not claim that any job is active, legitimate, eligible, or AI-permitted without source verification.",
  ].join(" ");
}

function normalizeSkillMatchText(value: string): string {
  return value.toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim().replace(/\s+/g, " ");
}

type FreelanceFitInput = { jobTitle: string; jobDescription: string };
type FreelanceFitOutput = {
  status: "screened_not_verified";
  executionOperator: "JARVIS";
  matchedCapabilities: string[];
  explicitRequirements: string[];
  ownerFactsRequired: string[];
  selfImprovementPotential: boolean;
  recommendation: "ready_for_practical_task_test" | "self_improvement_candidate" | "owner_or_human_requirement";
  reviewWarnings: string[];
};
function validateFreelanceFitInput(value: unknown): value is FreelanceFitInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const r = value as Record<string, unknown>;
  return Object.keys(r).length === 2 && typeof r.jobTitle === "string" &&
    r.jobTitle.trim().length >= 3 && r.jobTitle.length <= 160 &&
    typeof r.jobDescription === "string" && r.jobDescription.trim().length >= 20 &&
    r.jobDescription.length <= 4000;
}
function evaluateFreelanceFit(input: FreelanceFitInput, registeredTools: Array<{ name: string; description: string }>): FreelanceFitOutput {
  const text = normalizeSkillMatchText(input.jobTitle + " " + input.jobDescription);
  const aliases: Record<string, string[]> = {
    "research.run": ["research", "web research", "online research", "product research", "source research"],
    "research.compare": ["comparison", "compare", "competitive analysis"],
    "web.search": ["web search", "web research", "internet research", "online research"],
    "math.calculate": ["calculation", "arithmetic", "mathematical"],
    "food.calculate": ["food science", "food formulation", "nutrition calculation", "food calculation"],
    "freelance.evaluate": ["freelance project screening", "job listing evaluation"],
    "freelance.proposal.draft": ["proposal drafting", "freelance proposal"],
    "business.research.deliver": [
      "business research", "company contact research", "public business research",
      "business lead research", "company leads", "public contact research",
      "prospect list", "lead list", "business directory research",
    ],
    "marketplace.peopleperhour.projects.recommended": ["peopleperhour recommended projects", "people per hour recommended jobs", "recommended freelance projects"],
    "marketplace.peopleperhour.projects.search": ["peopleperhour project search", "people per hour project search"],
    "marketplace.peopleperhour.projects.read": ["peopleperhour project review", "people per hour project review"],
  };
  const matchedCapabilities = registeredTools
    .filter((tool) => (aliases[tool.name] || []).some((term) =>
      text.includes(" " + normalizeSkillMatchText(term) + " ") || text.startsWith(normalizeSkillMatchText(term) + " ")))
    .map((tool) => tool.name)
    .slice(0, 12);
  const explicitRequirements = [...new Set((input.jobDescription.match(/(?:must have|required|requirements?|experience with|proficient in|deliver|provide|create|build)\s+[^.\n;]{3,120}/gi) || []).map((s) => s.trim()).slice(0, 10))];
  const hardRequirementPatterns = [
    /\b(?:licensed?|licen[cs]e|certification|certified|professional registration|security clearance)\b/i,
    /\b(?:degree required|bachelor'?s degree required|master'?s degree required|PhD required)\b/i,
    /\b(?:citizen only|must be a citizen|work authorization required|visa sponsorship unavailable)\b/i,
    /\b(?:on[- ]site|in[- ]person|physical presence|must be human|human only)\b/i,
  ];
  const ownerFactsRequired = hardRequirementPatterns.filter((pattern) =>
    pattern.test(input.jobTitle + " " + input.jobDescription)).map(() =>
    "This listing contains a human credential, work-authorization or physical-presence requirement that must be checked against the account owner.");
  const selfImprovementPotential = ownerFactsRequired.length === 0;
  const recommendation = !selfImprovementPotential ? "owner_or_human_requirement" :
    matchedCapabilities.length > 0 ? "ready_for_practical_task_test" : "self_improvement_candidate";
  return {
    status: "screened_not_verified",
    executionOperator: "JARVIS",
    matchedCapabilities,
    explicitRequirements,
    ownerFactsRequired,
    selfImprovementPotential,
    recommendation,
    reviewWarnings: [
      "Registered tools indicate narrow available functions, not proven end-to-end delivery; run a representative task test and quality evaluation before applying.",
      "If a missing capability is learnable, run bounded self-improvement and independent tests before promising the work.",
      "Use the owner profile only for account identity and facts genuinely required about the human account holder; never invent owner qualifications.",
      "Verify the listing, client, budget, deadline, country eligibility, payout and platform rules on official pages before any external commitment.",
    ],
  };
}

type FreelanceProposalInput = { jobTitle: string; jobDescription: string };
type FreelanceProposalOutput = {
  status: "draft_for_user_review";
  executionOperator: "JARVIS";
  proposal: string;
  factsToConfirm: string[];
  safety: string;
};
function validateFreelanceProposalInput(value: unknown): value is FreelanceProposalInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 2 &&
    typeof record.jobTitle === "string" && record.jobTitle.trim().length >= 3 && record.jobTitle.length <= 160 &&
    typeof record.jobDescription === "string" && record.jobDescription.trim().length >= 20 && record.jobDescription.length <= 3000;
}
function draftFreelanceProposal(input: FreelanceProposalInput): FreelanceProposalOutput {
  const proposal = [
    "Hello,",
    "",
    "I reviewed your project, “" + input.jobTitle.trim() + ",” and would like to confirm whether my workflow is a fit.",
    "",
    "My understanding of the requested work: " + input.jobDescription.trim().slice(0, 900),
    "",
    "Execution approach:",
    "1. Break the brief into measurable deliverables, acceptance criteria and a clear timeline.",
    "2. Use the available JARVIS research and specialist tools, and develop/test any missing capability before committing to work that depends on it.",
    "3. Quality-check the deliverable against your requirements, correct identified issues and provide the agreed files and evidence.",
    "",
    "I will follow the marketplace's rules on AI-assisted work and disclose JARVIS assistance wherever required. I will confirm the exact scope and feasibility before accepting a contract.",
    "",
    "Could you confirm the preferred deliverable format, deadline, budget and any required standards or reference files?",
    "",
    "Thank you for considering the proposal.",
  ].join("\n");
  return {
    status: "draft_for_user_review",
    executionOperator: "JARVIS",
    proposal,
    factsToConfirm: [
      "Verify that the marketplace and client permit JARVIS-assisted execution; follow any required AI disclosure rules.",
      "Run a representative task test and quality check before making a capability or delivery commitment.",
      "Confirm the account owner's profile identity and any genuinely required human qualifications without inventing credentials.",
      "Confirm scope, price, deadline, deliverables and revision terms before sending.",
    ],
    safety: "Draft only. Nothing has been sent, submitted, accepted or agreed. External submission and contract actions remain approval-gated.",
  };
}

type ScholarshipProfile = {
  nationality: string;
  degreeLevel: string;
  field: string;
  asOfDate: string;
};

type ScholarshipOpportunity = {
  title: string;
  officialUrl: string;
  deadline?: string;
  eligibleNationalities?: string[];
  degreeLevels?: string[];
  fields?: string[];
  fundingCoverage?: "full" | "partial" | "unknown";
};

type ScholarshipDiscoveryInput = {
  nationality: string;
  degreeLevel: string;
  field: string;
};

type ScholarshipDiscoveryOutput = {
  query: string;
  checkedAt: string;
  verification: "candidate_unverified";
  results: Array<{ title: string; url: string; snippet: string }>;
  limitation: string;
};

function validateScholarshipDiscoveryInput(value: unknown): value is ScholarshipDiscoveryInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  const allowed = ["nationality", "degreeLevel", "field"];
  return Object.keys(record).length === allowed.length &&
    allowed.every((key) => Object.hasOwn(record, key) &&
      typeof record[key] === "string" &&
      (record[key] as string).trim().length >= 2 &&
      (record[key] as string).length <= 100);
}

type ScholarshipEvaluationInput = {
  profile: ScholarshipProfile;
  opportunities: ScholarshipOpportunity[];
};

type ScholarshipEvaluationOutput = {
  evaluations: Array<{
    title: string;
    officialUrl: string;
    status: "matches_supplied_criteria" | "ineligible_on_supplied_criteria" | "needs_verification";
    fundingCoverage: "full" | "partial" | "unknown";
    reasons: string[];
    unknownCriteria: string[];
    deadline: string | null;
  }>;
};

function isIsoDate(value: unknown): value is string {
  return typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value) &&
    !Number.isNaN(Date.parse(value + "T00:00:00Z")) &&
    new Date(value + "T00:00:00Z").toISOString().slice(0, 10) === value;
}

function validateScholarshipEvaluationInput(value: unknown): value is ScholarshipEvaluationInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  if (Object.keys(record).length !== 2 || !record.profile || typeof record.profile !== "object" ||
      Array.isArray(record.profile) || !Array.isArray(record.opportunities) ||
      record.opportunities.length < 1 || record.opportunities.length > 30) return false;
  const profile = record.profile as Record<string, unknown>;
  if (Object.keys(profile).length !== 4 ||
      !["nationality", "degreeLevel", "field", "asOfDate"].every((key) => Object.hasOwn(profile, key)) ||
      !["nationality", "degreeLevel", "field"].every((key) =>
        typeof profile[key] === "string" && (profile[key] as string).trim().length >= 2 &&
        (profile[key] as string).length <= 100) || !isIsoDate(profile.asOfDate)) return false;

  const allowed = new Set(["title", "officialUrl", "deadline", "eligibleNationalities",
    "degreeLevels", "fields", "fundingCoverage"]);
  return record.opportunities.every((candidate) => {
    if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) return false;
    const item = candidate as Record<string, unknown>;
    if (Object.keys(item).some((key) => !allowed.has(key)) ||
        typeof item.title !== "string" || item.title.trim().length < 2 || item.title.length > 200 ||
        typeof item.officialUrl !== "string" || item.officialUrl.length > 2048) return false;
    try {
      const url = new URL(item.officialUrl);
      if (url.protocol !== "https:" || !url.hostname.includes(".") || url.username || url.password) return false;
    } catch { return false; }
    if (item.deadline !== undefined && !isIsoDate(item.deadline)) return false;
    for (const key of ["eligibleNationalities", "degreeLevels", "fields"]) {
      if (item[key] !== undefined && (!Array.isArray(item[key]) ||
          (item[key] as unknown[]).length > 100 ||
          !(item[key] as unknown[]).every((entry) =>
            typeof entry === "string" && entry.trim().length >= 2 && entry.length <= 100))) return false;
    }
    return item.fundingCoverage === undefined ||
      ["full", "partial", "unknown"].includes(String(item.fundingCoverage));
  });
}

function evaluateScholarships(input: ScholarshipEvaluationInput): ScholarshipEvaluationOutput {
  const profile = input.profile;
  const evaluations = input.opportunities.map((item) => {
    const reasons: string[] = [];
    const unknownCriteria: string[] = [];
    let rejected = false;
    const checks: Array<[string, string, string[] | undefined]> = [
      ["nationality", profile.nationality, item.eligibleNationalities],
      ["degree level", profile.degreeLevel, item.degreeLevels],
      ["field of study", profile.field, item.fields],
    ];
    for (const [label, actual, accepted] of checks) {
      if (!accepted || accepted.length === 0) {
        unknownCriteria.push(label);
        continue;
      }
      const match = accepted.some((entry) => entry.trim().toLowerCase() === actual.trim().toLowerCase());
      if (match) reasons.push(label + " matches the supplied eligibility list.");
      else {
        rejected = true;
        reasons.push(label + " does not match the supplied eligibility list.");
      }
    }
    if (!item.deadline) unknownCriteria.push("deadline");
    else if (item.deadline < profile.asOfDate) {
      rejected = true;
      reasons.push("The supplied deadline is before the evaluation date.");
    } else reasons.push("The supplied deadline has not passed as of " + profile.asOfDate + ".");
    if (unknownCriteria.length > 0) {
      reasons.push("Verify missing criteria directly on the official opportunity page before applying.");
    }
    return {
      title: item.title.trim(),
      officialUrl: item.officialUrl,
      status: rejected ? "ineligible_on_supplied_criteria" as const :
        unknownCriteria.length === 0 ? "matches_supplied_criteria" as const : "needs_verification" as const,
      fundingCoverage: item.fundingCoverage || "unknown",
      reasons,
      unknownCriteria,
      deadline: item.deadline || null,
    };
  });
  return { evaluations };
}

type CapabilityAssessmentInput = { goal: string };
type CapabilityGapStatus = "not_implemented" | "partially_implemented" | "wired_unqualified";
type CapabilityAssessmentGap = {
  capability: string;
  status: CapabilityGapStatus;
  reason: string;
  nextStep: string;
  registeredTools: string[];
  missingTools: string[];
};
type CapabilityAssessmentOutput = {
  goal: string;
  assessedAt: string;
  availableTools: Array<{ name: string; description: string; requiredScopes: string[] }>;
  capabilityGaps: CapabilityAssessmentGap[];
  boundary: string;
};

function validateCapabilityAssessmentInput(value: unknown): value is CapabilityAssessmentInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 1 && typeof record.goal === "string" &&
    record.goal.trim().length >= 3 && record.goal.length <= 500;
}

function assessCapabilityGoal(goal: string, tools: ReturnType<ToolRegistry["list"]>): CapabilityAssessmentOutput {
  const normalized = goal.toLowerCase();
  const toolNames = tools.map((tool) => tool.name);
  const related = (patterns: RegExp[]) => toolNames.filter((name) => patterns.some((pattern) => pattern.test(name)));
  const definitions: Array<{
    pattern: RegExp;
    capability: string;
    requiredTools: string[];
    partialPatterns: RegExp[];
    missingReason: string;
    partialReason: string;
    wiredReason: string;
    nextStep: string;
  }> = [
    {
      pattern: /\b(?:install|download|play store|app store)\b/,
      capability: "Android app acquisition",
      requiredTools: ["android.apps.install"],
      partialPatterns: [/^android\.apps\./],
      missingReason: "No approved Play Store discovery or Android package-installer hand-off is registered.",
      partialReason: "Some Android app acquisition tools are registered, but the complete user-confirmed installer path is missing.",
      wiredReason: "The Android installer tool is registered but still requires independent device qualification and OS-confirmed install testing.",
      nextStep: "Implement package identity/signature checks and an owner-confirmed Android installer hand-off; preserve Android's per-source permission and system confirmation.",
    },
    {
      pattern: /\b(?:create|register|sign up|account|profile|login)\b/,
      capability: "External account lifecycle",
      requiredTools: ["identity.account.create", "identity.account.verify", "identity.account.manage"],
      partialPatterns: [/^marketplace\.[a-z0-9_-]+\.account\./, /^owner\.session\.verify$/],
      missingReason: "No provider account onboarding, identity-verification and lifecycle integration is registered.",
      partialReason: "Some provider account-status or owner-session tools are registered, but account onboarding and full identity lifecycle are not implemented.",
      wiredReason: "Account lifecycle tools are registered but still require independent provider identity and authorization qualification.",
      nextStep: "Add only official account/OAuth flows with owner-controlled consent and provider identity verification; never collect passwords or bypass checks.",
    },
    {
      pattern: /\b(?:freelance|client|upwork|fiverr|proposal|contract)\b/,
      capability: "Freelance marketplace workflow",
      requiredTools: [
        "marketplace.peopleperhour.account.status",
        "marketplace.peopleperhour.projects.search",
        "marketplace.peopleperhour.projects.read",
        "marketplace.peopleperhour.proposals.prepare",
        "marketplace.peopleperhour.proposals.submit",
        "marketplace.peopleperhour.proposals.list",
        "marketplace.peopleperhour.workstreams.list",
        "marketplace.peopleperhour.workstreams.read",
      ],
      partialPatterns: [/^marketplace\.[a-z0-9_-]+\./],
      missingReason: "No official marketplace discovery, proposal or contract tools are registered.",
      partialReason: "Some official marketplace tools are registered, but the complete account, discovery, proposal and active-contract path is incomplete.",
      wiredReason: "The current marketplace workflow is wired, but live credentials, owner identity, platform authorization and independent postcondition qualification are still required.",
      nextStep: "Complete missing provider routes, then independently qualify the live account, proposal review, award, funded WorkStream and delivery postconditions before enabling external actions.",
    },
    {
      pattern: /\b(?:submit|deliver|upload|send work)\b/,
      capability: "External deliverable submission",
      requiredTools: ["marketplace.peopleperhour.deliverables.prepare", "marketplace.peopleperhour.deliverables.submit"],
      partialPatterns: [/\.deliverables\./, /^income\.writing\.artifact\.create$/, /^business\.research\.deliver$/],
      missingReason: "No provider-backed deliverable submission and receipt-verification tools are registered.",
      partialReason: "Deliverable creation or part of a provider delivery flow is registered, but complete submission and receipt verification are missing.",
      wiredReason: "Deliverable creation and submission tools are registered but still require a qualified executor, live provider authorization and independent delivery-receipt tests.",
      nextStep: "Complete provider-specific submission/read-back and quality checks; require the exact contract, active WorkStream and owner approval before delivery.",
    },
    {
      pattern: /\b(?:payment|payout|withdraw|bank|money|invoice)\b/,
      capability: "Financial account and payout workflow",
      requiredTools: [
        "payout.adapter.destination.read",
        "payout.adapter.withdrawal.submit",
        "payout.adapter.withdrawal.read",
        "payout.destination.verify",
      ],
      partialPatterns: [/^marketplace\.[a-z0-9_-]+\.(?:earnings|invoices)\./, /^payout\./],
      missingReason: "No provider-supported payout adapter or verified payout-destination flow is registered.",
      partialReason: "Invoice and marketplace-balance reads may be available, but provider withdrawal, destination verification and settlement reconciliation are missing.",
      wiredReason: "Payout adapter tools are registered but destination ownership and real provider settlement still require independent qualification.",
      nextStep: "Add only provider-supported payout status and owner-approved withdrawal flows; verify the user-owned destination privately and reconcile provider settlement before reporting received money.",
    },
  ];
  const capabilityGaps: CapabilityAssessmentGap[] = definitions
    .filter((definition) => definition.pattern.test(normalized))
    .map((definition) => {
      const registeredRequired = definition.requiredTools.filter((name) => toolNames.includes(name));
      const missingTools = definition.requiredTools.filter((name) => !toolNames.includes(name));
      const relatedTools = related(definition.partialPatterns);
      const status: CapabilityGapStatus = missingTools.length === 0
        ? "wired_unqualified"
        : relatedTools.length > 0
          ? "partially_implemented"
          : "not_implemented";
      const reason = status === "wired_unqualified"
        ? definition.wiredReason
        : status === "partially_implemented"
          ? definition.partialReason
          : definition.missingReason;
      const nextStep = status === "wired_unqualified"
        ? "Run independent live qualification and exact postcondition tests; registration alone does not establish production readiness."
        : definition.nextStep;
      return {
        capability: definition.capability,
        status,
        reason,
        nextStep,
        registeredTools: [...new Set([...registeredRequired, ...relatedTools])].sort().slice(0, 20),
        missingTools: missingTools.slice(0, 20),
      };
    });
  const words = new Set(normalized.match(/[a-z0-9]{3,}/g) || []);
  const availableTools = tools.map((tool) => {
    const descriptionWords = new Set((tool.name + " " + tool.description).toLowerCase().match(/[a-z0-9]{3,}/g) || []);
    let overlap = 0;
    for (const word of words) if (descriptionWords.has(word)) overlap += 1;
    return { tool, overlap };
  }).filter((item) => item.overlap > 0).sort((a, b) => b.overlap - a.overlap)
    .slice(0, 8).map(({ tool }) => ({
      name: tool.name, description: tool.description, requiredScopes: [...tool.requiredScopes],
    }));
  return {
    goal: goal.trim(), assessedAt: new Date().toISOString(), availableTools, capabilityGaps,
    boundary: "This inventory is not execution or permission; it distinguishes missing integrations from partially wired and wired-but-unqualified tools. Registration is not qualification, and missing capabilities must be researched, implemented, tested and authorized before external side effects.",
  };
}

export function registerCoreTools(registry: ToolRegistry, webSearch?: WebSearchHandler): void {
  registry.register<MathInput, MathOutput>({
    name: "math.calculate",
    version: "1.0.0",
    description: "Safely evaluate basic arithmetic expressions.",
    requiredScopes: [],
    timeoutMs: 500,
    idempotent: true,
    maxAttempts: 1,
    validate: validateMathInput,
    execute: async ({ expression }) => ({
      expression,
      result: new ArithmeticParser(expression).parse(),
    }),
    verify: (input, output) =>
      output.expression === input.expression &&
      Number.isFinite(output.result) &&
      output.result === new ArithmeticParser(input.expression).parse(),
  });

  if (webSearch) {
    registry.register<{ query: string }, WebSearchOutput>({
      name: "web.search",
      version: "1.0.0",
      description: "Read-only public web search. Input schema: { query: string }. Returns up to eight HTTPS source URLs and short snippets.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateWebSearchInput,
      execute: async ({ query }, context) => {
        const result = await webSearch(query.trim(), context.signal);
        return { query: query.trim(), results: trustedPublicResults(result) };
      },
      verify: (input, output) => output.query === input.query.trim() && verifyTrustedPublicResults(output),
    });

    registry.register<FreelanceDiscoveryInput, FreelanceDiscoveryOutput>({
      name: "freelance.discover", version: "1.0.0",
      description: "Income Opportunity specialist: discover Google-indexed and other permitted public paid digital-work leads worldwide using JARVIS's registered tools and self-improvement potential, not the owner's CV. Returns unverified leads only; it never signs in, bypasses platform controls, contacts clients, accepts work, or submits proposals.",
      requiredScopes: [], timeoutMs: 25_000, idempotent: true, maxAttempts: 1,
      validate: validateFreelanceDiscoveryInput,
      execute: async ({ country }, context) => {
        const query = buildFreelanceDiscoveryQuery(country, registry.list());
        const result = await webSearch(query, context.signal);
        return { query, checkedAt: new Date().toISOString(), verification: "candidate_unverified",
          results: trustedMarketplaceResults(result),
          limitation: "These are Google-indexed or other public search leads, not verified active contracts or guaranteed legitimate jobs. JARVIS searches by its own registered capabilities and self-improvement potential, not the owner's CV. Verify the source, client, scope, budget, country eligibility, payout, and explicit AI/automation permission before any commitment or automated interaction. JARVIS has not signed in, bypassed controls, contacted anyone, accepted work or submitted a proposal." };
      },
      verify: (input, output) => {
        const expectedQuery = buildFreelanceDiscoveryQuery(input.country, registry.list());
        return output.query === expectedQuery &&
          output.verification === "candidate_unverified" &&
          Number.isFinite(Date.parse(output.checkedAt)) &&
          output.results.length <= 8 &&
          output.results.every((item) =>
            verifyTrustedPublicResults({ query: output.query, results: [item] })
          ) &&
          output.limitation === "These are Google-indexed or other public search leads, not verified active contracts or guaranteed legitimate jobs. JARVIS searches by its own registered capabilities and self-improvement potential, not the owner's CV. Verify the source, client, scope, budget, country eligibility, payout, and explicit AI/automation permission before any commitment or automated interaction. JARVIS has not signed in, bypassed controls, contacted anyone, accepted work or submitted a proposal.";
      },
    });

    registry.register<ScholarshipDiscoveryInput, ScholarshipDiscoveryOutput>({
      name: "scholarships.discover",
      version: "1.0.0",
      description: "Scholarship Manager: discover public scholarship opportunity candidates using a trusted read-only web search adapter. Returns HTTPS result URLs and snippets explicitly marked unverified; it does not assert eligibility, funding, deadlines, or that a result is an official awarding body.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateScholarshipDiscoveryInput,
      execute: async ({ nationality, degreeLevel, field }, context) => {
        const query = [nationality.trim(), degreeLevel.trim(), field.trim(),
          "scholarship funding eligibility deadline official university government"].join(" ");
        const result = await webSearch(query, context.signal);
        return {
          query,
          checkedAt: new Date().toISOString(),
          verification: "candidate_unverified",
          results: trustedPublicResults(result).slice(0, 8),
          limitation: "Search results are leads only. Confirm the awarding body, nationality and degree eligibility, full funding coverage, deadline, and application status on the linked official page before treating an opportunity as eligible.",
        };
      },
      verify: (input, output) => {
        const expectedQuery = [input.nationality.trim(), input.degreeLevel.trim(), input.field.trim(),
          "scholarship funding eligibility deadline official university government"].join(" ");
        return output.query === expectedQuery &&
          output.verification === "candidate_unverified" &&
          Number.isFinite(Date.parse(output.checkedAt)) &&
          output.results.length <= 8 &&
          verifyTrustedPublicResults({ query: output.query, results: output.results }) &&
          output.limitation === "Search results are leads only. Confirm the awarding body, nationality and degree eligibility, full funding coverage, deadline, and application status on the linked official page before treating an opportunity as eligible.";
      },
    });

    registry.register<{ dimensions: string[] }, ResearchComparisonOutput>({
      name: "research.compare",
      version: "1.0.0",
      description: "Research Lab comparison specialist: independently search two to four public dimensions and return separate source-backed evidence groups. Input schema: { dimensions: string[] }.",
      requiredScopes: [],
      timeoutMs: 90_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateResearchComparisonInput,
      execute: async ({ dimensions }, context) => {
        const comparisons: ResearchComparisonOutput["comparisons"] = [];
        for (const dimension of dimensions) {
          const query = dimension.trim();
          const result = await webSearch(query, context.signal);
          const findings = trustedPublicResults(result);
          comparisons.push({ dimension: query, findings, sourceCount: findings.length });
        }
        return { comparisons };
      },
      verify: (input, output) => Array.isArray(output.comparisons) &&
        output.comparisons.length === input.dimensions.length &&
        output.comparisons.every((group, index) =>
          group.dimension === input.dimensions[index].trim() &&
          Array.isArray(group.findings) && group.findings.length <= 8 &&
          group.sourceCount === group.findings.length &&
          verifyTrustedPublicResults({ query: group.dimension, results: group.findings })
        ),
    });

    registry.register<{ query: string }, ResearchOutput>({
      name: "research.run",
      version: "1.0.0",
      description: "Research Lab specialist: investigate a public topic using read-only web search and return up to eight verified HTTPS source findings with snippets. Input schema: { query: string }.",
      requiredScopes: [],
      timeoutMs: 25_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateWebSearchInput,
      execute: async ({ query }, context) => {
        const result = await webSearch(query.trim(), context.signal);
        const findings = trustedPublicResults(result);
        return { query: query.trim(), findings, sourceCount: findings.length };
      },
      verify: (input, output) => output.query === input.query.trim() &&
        output.sourceCount === output.findings.length &&
        output.findings.length <= 8 &&
        verifyTrustedPublicResults({ query: output.query, results: output.findings }),
    });
  }

    registry.register<FreelanceFitInput, FreelanceFitOutput>({
      name: "freelance.evaluate", version: "1.0.0",
      description: "Evaluate a freelance listing against JARVIS registered tools and identify practical-test or self-improvement needs. Does not score the owner's qualifications or prove client legitimacy.",
      requiredScopes: [], timeoutMs: 1_000, idempotent: true, maxAttempts: 1,
      validate: validateFreelanceFitInput,
      execute: async (input) => evaluateFreelanceFit(input, registry.list()),
      verify: (input, output) =>
        JSON.stringify(output) === JSON.stringify(evaluateFreelanceFit(input, registry.list())),
    });

    registry.register<FreelanceProposalInput, FreelanceProposalOutput>({
      name: "freelance.proposal.draft",
      version: "1.0.0",
      description: "Draft a truthful JARVIS-execution proposal without relying on the owner's qualifications or inventing human experience. Follows platform AI-assistance disclosure rules; review-only and never submits or contacts a client.",
      requiredScopes: [],
      timeoutMs: 1_000,
      idempotent: true,
      maxAttempts: 1,
      validate: validateFreelanceProposalInput,
      execute: async (input) => draftFreelanceProposal(input),
      verify: (input, output) =>
        JSON.stringify(output) === JSON.stringify(draftFreelanceProposal(input)),
    });

  // Deterministic eligibility screening over user-supplied opportunity facts.
  // Missing criteria remain unknown; this tool never invents eligibility or deadlines.
  registry.register<CapabilityAssessmentInput, CapabilityAssessmentOutput>({
    name: "capabilities.assess",
    version: "1.0.0",
    description: "Compare a user goal against the live registered tool catalog and identify missing integrations and safe next steps. Read-only; does not install apps, create accounts, contact clients, submit work or move money.",
    requiredScopes: [], timeoutMs: 1_000, idempotent: true, maxAttempts: 1,
    validate: validateCapabilityAssessmentInput,
    execute: async ({ goal }) => assessCapabilityGoal(goal, registry.list()),
    verify: (input, output) => {
      const expected = assessCapabilityGoal(input.goal, registry.list());
      return output.goal === expected.goal &&
        Number.isFinite(Date.parse(output.assessedAt)) &&
        JSON.stringify(output.availableTools) === JSON.stringify(expected.availableTools) &&
        JSON.stringify(output.capabilityGaps) === JSON.stringify(expected.capabilityGaps) &&
        output.boundary === expected.boundary;
    },
  });

  registry.register<ScholarshipEvaluationInput, ScholarshipEvaluationOutput>({
    name: "scholarships.evaluate",
    version: "1.0.0",
    description: "Screen up to 30 scholarship opportunities against supplied nationality, degree level, field, deadline and funding facts. Returns matched, excluded or needs-verification results with official URLs; does not discover or verify live awards.",
    requiredScopes: [],
    timeoutMs: 1_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateScholarshipEvaluationInput,
    execute: async (input) => evaluateScholarships(input),
    verify: (input, output) =>
      JSON.stringify(output) === JSON.stringify(evaluateScholarships(input)),
  });
}

/** Match only explicit calculator commands; ordinary chat stays on the model path. */
export function extractExplicitMathExpression(message: string): string | null {
  const match = /^(?:calculate|compute|solve)\s+(.+?)\s*[?]?$/i.exec(message.trim());
  if (!match) return null;
  const expression = match[1].trim();
  if (!expression || expression.length > 200) return null;
  // Natural-language food/science requests must reach the Brain tool selector,
  // not be misclassified as raw arithmetic expressions.
  if (!/^[0-9eE+\-*/().\s]+$/.test(expression)) return null;
  return expression;
}
