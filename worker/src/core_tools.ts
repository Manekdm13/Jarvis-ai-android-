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
        !url.username && !url.password && url.hostname !== "google.com" &&
        !url.hostname.endsWith(".google.com");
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
        !url.username && !url.password && url.hostname !== "google.com" &&
        !url.hostname.endsWith(".google.com");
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


type FreelanceDiscoveryInput = { skills: string[]; workSummary: string };
type FreelanceDiscoveryOutput = {
  query: string; checkedAt: string; verification: "candidate_unverified";
  results: WebSearchResult[]; limitation: string;
};
function validateFreelanceDiscoveryInput(value: unknown): value is FreelanceDiscoveryInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  return Object.keys(record).length === 2 && Array.isArray(record.skills) &&
    record.skills.length >= 1 && record.skills.length <= 12 &&
    record.skills.every((skill) => typeof skill === "string" && skill.trim().length >= 2 && skill.length <= 60) &&
    new Set(record.skills.map((skill) => (skill as string).trim().toLowerCase())).size === record.skills.length &&
    typeof record.workSummary === "string" && record.workSummary.trim().length >= 10 && record.workSummary.length <= 300;
}
function trustedMarketplaceResults(value: unknown): WebSearchResult[] {
  return trustedPublicResults(value).filter((item) => {
    try {
      const host = new URL(item.url).hostname.toLowerCase();
      return host === "upwork.com" || host.endsWith(".upwork.com") ||
        host === "freelancer.com" || host.endsWith(".freelancer.com");
    } catch { return false; }
  }).slice(0, 8);
}

type FreelanceFitInput = { jobTitle: string; jobDescription: string; profileSkills: string[]; profileSummary: string; relevantExperience: string };
type FreelanceFitOutput = { status: "screened_not_verified"; textMatchScore: number; matchedSkills: string[]; unmatchedProfileSkills: string[]; explicitRequirements: string[]; reviewWarnings: string[]; recommendation: "strong_text_match" | "partial_text_match" | "weak_text_match" };
function validateFreelanceFitInput(value: unknown): value is FreelanceFitInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const r = value as Record<string, unknown>;
  const keys = ["jobTitle", "jobDescription", "profileSkills", "profileSummary", "relevantExperience"];
  return Object.keys(r).length === keys.length && keys.every((key) => Object.hasOwn(r, key)) &&
    typeof r.jobTitle === "string" && r.jobTitle.trim().length >= 3 && r.jobTitle.length <= 160 &&
    typeof r.jobDescription === "string" && r.jobDescription.trim().length >= 20 && r.jobDescription.length <= 4000 &&
    Array.isArray(r.profileSkills) && r.profileSkills.length >= 1 && r.profileSkills.length <= 20 &&
    r.profileSkills.every((s) => typeof s === "string" && s.trim().length >= 2 && s.length <= 60) &&
    new Set(r.profileSkills.map((s) => (s as string).trim().toLowerCase())).size === r.profileSkills.length &&
    typeof r.profileSummary === "string" && r.profileSummary.trim().length >= 10 && r.profileSummary.length <= 1000 &&
    typeof r.relevantExperience === "string" && r.relevantExperience.length <= 1000;
}
function normalizeSkillMatchText(value: string): string {
  return value.toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ").trim().replace(/\s+/g, " ");
}

function evaluateFreelanceFit(input: FreelanceFitInput): FreelanceFitOutput {
  // Normalize punctuation and whitespace, then match whole token phrases. Plain
  // substring matching incorrectly treated "Excel" as present in "excellent".
  const text = " " + normalizeSkillMatchText(input.jobTitle + " " + input.jobDescription) + " ";
  const matchedSkills = input.profileSkills.filter((skill) => {
    const phrase = normalizeSkillMatchText(skill);
    return phrase.length > 0 && text.includes(" " + phrase + " ");
  });
  const unmatchedProfileSkills = input.profileSkills.filter((skill) => !matchedSkills.includes(skill));
  const explicitRequirements = [...new Set((input.jobDescription.match(/(?:must have|required|requirement[s]?|experience with|proficient in)\s+[^.\n;]{3,100}/gi) || []).map((s) => s.trim()).slice(0, 8))];
  const textMatchScore = Math.round((matchedSkills.length / input.profileSkills.length) * 100);
  const reviewWarnings = [
    "This is keyword overlap, not proof of competence, portfolio quality, client legitimacy, or likelihood of winning the project.",
    "Manually verify every mandatory requirement, deliverable, budget, deadline, client history and platform terms before applying.",
  ];
  if (!input.relevantExperience.trim()) reviewWarnings.push("No relevant experience was supplied; do not claim prior client work or credentials.");
  if (explicitRequirements.length === 0) reviewWarnings.push("No clearly phrased explicit requirements were extracted; inspect the full listing manually.");
  return { status: "screened_not_verified", textMatchScore, matchedSkills, unmatchedProfileSkills, explicitRequirements, reviewWarnings,
    recommendation: textMatchScore >= 70 ? "strong_text_match" : textMatchScore >= 35 ? "partial_text_match" : "weak_text_match" };
}

type FreelanceProposalInput = {
  jobTitle: string;
  jobDescription: string;
  profileSummary: string;
  relevantExperience: string;
};
type FreelanceProposalOutput = {
  status: "draft_for_user_review";
  proposal: string;
  factsToConfirm: string[];
  safety: string;
};
function validateFreelanceProposalInput(value: unknown): value is FreelanceProposalInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const record = value as Record<string, unknown>;
  const keys = ["jobTitle", "jobDescription", "profileSummary", "relevantExperience"];
  return Object.keys(record).length === keys.length &&
    keys.every((key) => Object.hasOwn(record, key) && typeof record[key] === "string") &&
    (record.jobTitle as string).trim().length >= 3 && (record.jobTitle as string).length <= 160 &&
    (record.jobDescription as string).trim().length >= 20 && (record.jobDescription as string).length <= 3000 &&
    (record.profileSummary as string).trim().length >= 10 && (record.profileSummary as string).length <= 800 &&
    (record.relevantExperience as string).length <= 800;
}
function draftFreelanceProposal(input: FreelanceProposalInput): FreelanceProposalOutput {
  const experience = input.relevantExperience.trim();
  const evidence = experience
    ? "Relevant experience you supplied: " + experience
    : "Relevant project examples: [Add a real example, or remove this line if you do not have one.]";
  const proposal = [
    "Hello,",
    "",
    "I reviewed your project, “" + input.jobTitle.trim() + ",” and would be interested in helping.",
    "",
    "My understanding of the requested work: " + input.jobDescription.trim().slice(0, 900),
    "",
    "My background: " + input.profileSummary.trim(),
    evidence,
    "",
    "My proposed approach:",
    "1. Confirm the deliverables, acceptance criteria, timeline and any required format.",
    "2. Complete the work in clear stages and share a progress update before final delivery.",
    "3. Review the result against your requirements and address agreed revisions.",
    "",
    "A few points I would like to confirm before starting:",
    "- What is the expected final deliverable and preferred format?",
    "- What deadline and budget range have you set?",
    "- Are there reference files, standards or examples I should follow?",
    "",
    "Thank you for considering my proposal. I would be happy to discuss the scope.",
  ].join("\n");
  return {
    status: "draft_for_user_review",
    proposal,
    factsToConfirm: [
      "Confirm every profile and experience statement is accurate.",
      "Add a specific, genuine portfolio example if available; do not invent client work or credentials.",
      "Confirm price, delivery time, scope and revision terms before sending.",
      "Check the marketplace listing and client details directly before applying.",
    ],
    safety: "Draft only. Nothing has been sent, submitted, accepted or agreed. User review and explicit approval are required before any external action.",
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
type CapabilityAssessmentOutput = {
  goal: string;
  assessedAt: string;
  availableTools: Array<{ name: string; description: string; requiredScopes: string[] }>;
  capabilityGaps: Array<{ capability: string; status: "not_implemented"; reason: string; nextStep: string }>;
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
  const gapDefinitions: Array<[RegExp, string, string, string]> = [
    [/\b(?:install|download|play store|app store)\b/, "Android app acquisition", "No approved Play Store install or package-installer action is registered.", "Build package discovery and an owner-confirmed Android installer hand-off."],
    [/\b(?:create|register|sign up|account|profile|login)\b/, "External account lifecycle", "No authenticated account-creation or management adapter is registered.", "Add official OAuth/API adapters; never collect passwords or bypass identity checks."],
    [/\b(?:freelance|client|upwork|fiverr|proposal|contract)\b/, "Freelance marketplace workflow", "No marketplace adapter exists for compliant discovery, proposals, contracts or client messaging.", "Research official APIs and platform terms; add read-only discovery before approval-gated communication."],
    [/\b(?:submit|deliver|upload|send work)\b/, "External deliverable submission", "No registered external submission action or verified delivery receipt exists.", "Add platform-specific submission with artifact review, explicit confirmation and receipt verification."],
    [/\b(?:payment|payout|withdraw|bank|money|invoice)\b/, "Financial account and payout workflow", "No verified payout or financial transaction adapter is registered.", "Add provider-supported payout status and transaction confirmation; require approval for financial actions."],
  ];
  const capabilityGaps = gapDefinitions.filter(([pattern]) => pattern.test(normalized)).map(([, capability, reason, nextStep]) => ({
    capability, status: "not_implemented" as const, reason, nextStep,
  }));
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
    boundary: "This inventory is not execution or permission. Missing capabilities must be researched, implemented, tested and authorized before external side effects.",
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
      description: "Freelance Marketplace specialist: discover public Upwork and Freelancer project candidates from supplied skills and experience. Returns unverified leads only; it never signs in, contacts clients, accepts work, or submits proposals.",
      requiredScopes: [], timeoutMs: 25_000, idempotent: true, maxAttempts: 1,
      validate: validateFreelanceDiscoveryInput,
      execute: async ({ skills, workSummary }, context) => {
        const query = 'site:upwork.com/freelance-jobs/apply OR site:freelancer.com/projects ' +
          skills.map((skill) => skill.trim()).join(" ") + " " + workSummary.trim() +
          " freelance project job posting client requirements";
        const result = await webSearch(query, context.signal);
        return { query, checkedAt: new Date().toISOString(), verification: "candidate_unverified",
          results: trustedMarketplaceResults(result),
          limitation: "These are public search leads, not verified active contracts or guaranteed legitimate jobs. Open each listing, verify the client, scope, budget and terms on the marketplace, and prepare a proposal for your review. JARVIS has not signed in, contacted anyone, accepted work or submitted a proposal." };
      },
      verify: (input, output) => {
        const expectedQuery = 'site:upwork.com/freelance-jobs/apply OR site:freelancer.com/projects ' +
          input.skills.map((skill) => skill.trim()).join(" ") + " " + input.workSummary.trim() +
          " freelance project job posting client requirements";
        return output.query === expectedQuery &&
          output.verification === "candidate_unverified" &&
          Number.isFinite(Date.parse(output.checkedAt)) &&
          output.results.length <= 8 &&
          output.results.every((item) => {
            if (!verifyTrustedPublicResults({ query: output.query, results: [item] })) return false;
            const host = new URL(item.url).hostname.toLowerCase();
            return host === "upwork.com" || host.endsWith(".upwork.com") ||
              host === "freelancer.com" || host.endsWith(".freelancer.com");
          }) &&
          output.limitation === "These are public search leads, not verified active contracts or guaranteed legitimate jobs. Open each listing, verify the client, scope, budget and terms on the marketplace, and prepare a proposal for your review. JARVIS has not signed in, contacted anyone, accepted work or submitted a proposal.";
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
      description: "Screen a supplied freelance listing against user-provided skills and experience using transparent text overlap. Returns review warnings and extracted requirements; not proof of ability or client legitimacy.",
      requiredScopes: [], timeoutMs: 1_000, idempotent: true, maxAttempts: 1,
      validate: validateFreelanceFitInput,
      execute: async (input) => evaluateFreelanceFit(input),
      verify: (input, output) =>
        JSON.stringify(output) === JSON.stringify(evaluateFreelanceFit(input)),
    });

    registry.register<FreelanceProposalInput, FreelanceProposalOutput>({
      name: "freelance.proposal.draft",
      version: "1.0.0",
      description: "Draft a truthful, tailored freelance proposal from a supplied listing and user-provided profile facts. Returns a review-only draft; never submits or contacts a client.",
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
