import { ToolRegistry } from "./tool_registry.ts";

type VerificationCandidate = { title: string; url: string };
type VerificationInput = { country: string; candidates: VerificationCandidate[] };
type VerificationSource = { title: string; url: string; snippet: string };
type CandidateAssessment = {
  title: string;
  url: string;
  status: "official_source_candidates_found" | "no_official_source_found" | "search_unavailable";
  sources: VerificationSource[];
};
type VerificationOutput = {
  country: string;
  checkedAt: string;
  verification: "official_sources_unverified";
  candidates: CandidateAssessment[];
  limitations: string[];
};
type SearchHandler = (query: string, signal: AbortSignal) => Promise<{
  query: string;
  results: Array<{ title: string; url: string; snippet: string }>;
}>;

function validCandidate(candidate: unknown): candidate is VerificationCandidate {
  if (!candidate || typeof candidate !== "object" || Array.isArray(candidate)) return false;
  const item = candidate as Record<string, unknown>;
  if (Object.keys(item).length !== 2 || typeof item.title !== "string" ||
      item.title.trim().length < 2 || item.title.length > 240 ||
      typeof item.url !== "string" || item.url.length > 2048) return false;
  try {
    const url = new URL(item.url);
    return url.protocol === "https:" && !url.username && !url.password && !!url.hostname;
  } catch { return false; }
}

function validateInput(value: unknown): value is VerificationInput {
  if (!value || typeof value !== "object" || Array.isArray(value)) return false;
  const input = value as Record<string, unknown>;
  return Object.keys(input).length === 2 &&
    typeof input.country === "string" && input.country.trim().length >= 2 && input.country.length <= 80 &&
    Array.isArray(input.candidates) && input.candidates.length >= 1 && input.candidates.length <= 5 &&
    input.candidates.every(validCandidate);
}

function normalizedHost(value: string): string {
  return value.toLowerCase().replace(/^www\./, "").replace(/\.$/, "");
}

function sameProviderDomain(candidateUrl: string, sourceUrl: string): boolean {
  try {
    const candidateHost = normalizedHost(new URL(candidateUrl).hostname);
    const sourceHost = normalizedHost(new URL(sourceUrl).hostname);
    return sourceHost === candidateHost ||
      sourceHost.endsWith("." + candidateHost) ||
      candidateHost.endsWith("." + sourceHost);
  } catch { return false; }
}

function officialSourceCandidates(candidateUrl: string, value: unknown): VerificationSource[] {
  if (!value || typeof value !== "object" ||
      !Array.isArray((value as {results?: unknown}).results)) return [];
  const sources: VerificationSource[] = [];
  const seen = new Set<string>();
  for (const raw of (value as {results: unknown[]}).results.slice(0, 20)) {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) continue;
    const item = raw as Record<string, unknown>;
    if (typeof item.title !== "string" || typeof item.url !== "string") continue;
    try {
      const url = new URL(item.url);
      if (url.protocol !== "https:" || url.username || url.password ||
          !sameProviderDomain(candidateUrl, url.href) || seen.has(url.href)) continue;
      seen.add(url.href);
      sources.push({
        title: item.title.trim().slice(0, 240),
        url: url.href.slice(0, 2048),
        snippet: typeof item.snippet === "string" ? item.snippet.replace(/\s+/g, " ").trim().slice(0, 600) : "",
      });
      if (sources.length >= 3) break;
    } catch { /* Ignore malformed public search results. */ }
  }
  return sources;
}

export function registerIncomeSourceVerificationTool(registry: ToolRegistry, search: SearchHandler): void {
  registry.register<VerificationInput, VerificationOutput>({
    name: "income.opportunities.verify_sources",
    version: "1.0.0",
    description: "Find same-provider public source candidates about country eligibility, payout methods, fees and terms for unverified income leads. This is source discovery only; it never certifies a job, platform, client, payment method or earning claim.",
    requiredScopes: [],
    timeoutMs: 35_000,
    idempotent: true,
    maxAttempts: 1,
    validate: validateInput,
    execute: async (input, context) => {
      const candidates = await Promise.all(input.candidates.map(async (candidate): Promise<CandidateAssessment> => {
        const host = normalizedHost(new URL(candidate.url).hostname);
        const query = `site:${host} "${input.country.trim()}" eligibility payout payment methods fees terms official`;
        try {
          const result = await search(query, context.signal);
          const sources = officialSourceCandidates(candidate.url, result);
          return {
            title: candidate.title.trim().slice(0, 240),
            url: new URL(candidate.url).href,
            status: sources.length ? "official_source_candidates_found" : "no_official_source_found",
            sources,
          };
        } catch {
          return {
            title: candidate.title.trim().slice(0, 240),
            url: new URL(candidate.url).href,
            status: "search_unavailable",
            sources: [],
          };
        }
      }));
      return {
        country: input.country.trim(),
        checkedAt: new Date().toISOString(),
        verification: "official_sources_unverified",
        candidates,
        limitations: [
          "A same-provider search result is only a source candidate; its contents, freshness and legal authority have not been independently validated.",
          "Open the official source and confirm country eligibility, age requirements, supported payout methods, fees and current terms before proceeding.",
          "A provider domain match does not prove that a specific listing, client, recruiter or earning claim is genuine.",
          "No account was created, application submitted, customer contacted, advertisement published, contract accepted or money moved.",
        ],
      };
    },
    verify: (input, output) =>
      output.country === input.country.trim() &&
      output.verification === "official_sources_unverified" &&
      Number.isFinite(Date.parse(output.checkedAt)) &&
      output.candidates.length === input.candidates.length &&
      output.candidates.every((assessment, index) => {
        const candidate = input.candidates[index];
        return assessment.url === new URL(candidate.url).href &&
          assessment.title === candidate.title.trim().slice(0, 240) &&
          ["official_source_candidates_found", "no_official_source_found", "search_unavailable"].includes(assessment.status) &&
          assessment.sources.length <= 3 &&
          (assessment.status === "official_source_candidates_found" ? assessment.sources.length > 0 : assessment.sources.length === 0) &&
          assessment.sources.every((source) => {
            try {
              const url = new URL(source.url);
              return url.protocol === "https:" && !url.username && !url.password &&
                source.title.trim().length > 0 && source.title.length <= 240 &&
                source.snippet.length <= 600 && sameProviderDomain(candidate.url, source.url);
            } catch { return false; }
          });
      }) &&
      output.limitations.length === 4,
  });
}
