import { ToolRegistry } from "./tool_registry.ts";

type VerificationCandidate = { title: string; url: string };
type VerificationInput = { country: string; candidates: VerificationCandidate[] };
type VerificationSource = { title: string; url: string; snippet: string; pageRead: "read" | "unavailable" | "rejected_redirect"; httpStatus: number | null; pageTitle: string; evidenceExcerpt: string; reviewSignals: { countryMentioned: boolean; eligibilityLanguageFound: boolean; payoutLanguageFound: boolean; feeLanguageFound: boolean; termsLanguageFound: boolean } };
type CandidateAssessment = {
  title: string;
  url: string;
  status: "official_pages_read_unverified" | "official_source_candidates_found" | "no_official_source_found" | "search_unavailable";
  sources: VerificationSource[];
};
type VerificationOutput = {
  country: string;
  checkedAt: string;
  verification: "official_sources_unverified";
  candidates: CandidateAssessment[];
  limitations: string[];
};
type PageReader = (url: string, signal: AbortSignal) => Promise<{ finalUrl: string; httpStatus: number | null; title: string; text: string }>;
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
    return url.protocol === "https:" && !url.username && !url.password &&
      !!url.hostname && isKnownProviderDomain(url.href);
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

const KNOWN_PROVIDER_DOMAINS = [
  "upwork.com", "freelancer.com", "fiverr.com", "linkedin.com", "indeed.com",
  "wellfound.com", "remoteok.com", "weworkremotely.com", "clickworker.com",
  "toloka.ai", "appen.com", "oneforma.com", "prolific.com", "usertesting.com",
  "dataannotation.tech", "google.com", "youtube.com", "tiktok.com", "patreon.com",
  "ko-fi.com", "peopleperhour.com",
];

function knownProviderRootDomain(value: string): string | null {
  try {
    const host = normalizedHost(new URL(value).hostname);
    return KNOWN_PROVIDER_DOMAINS.find((domain) => host === domain || host.endsWith("." + domain)) || null;
  } catch { return null; }
}

function isKnownProviderDomain(value: string): boolean {
  return knownProviderRootDomain(value) !== null;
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

/**
 * Allow only HTTPS requests to the exact official source host, its provider
 * root, or that root's www host. This is checked before Chromium issues each
 * navigation, redirect, or subresource request; post-navigation URL checks
 * remain as a separate verification layer.
 */
export function isAllowedOfficialSourceRequest(sourceUrl: string, requestUrl: string): boolean {
  try {
    const source = new URL(sourceUrl);
    const request = new URL(requestUrl);
    const host = normalizedHost(request.hostname);
    const sourceHost = normalizedHost(source.hostname);
    const ipv4Parts = host.split(".");
    const isIpv4Literal = ipv4Parts.length === 4 &&
      ipv4Parts.every((part) => /^[0-9]{1,3}$/.test(part) && Number(part) <= 255);
    const isIpLiteral = isIpv4Literal || host.includes(":");
    const isLocalHost = host === "localhost" || host.endsWith(".localhost") ||
      host.endsWith(".local") || host.endsWith(".internal") || host.endsWith(".test");
    const sourceRoot = knownProviderRootDomain(source.href);
    const requestRoot = knownProviderRootDomain(request.href);
    const allowedHosts = sourceRoot ? [sourceHost, sourceRoot, "www." + sourceRoot] : [];
    return source.protocol === "https:" && !source.username && !source.password &&
      !source.port && sourceRoot !== null &&
      request.protocol === "https:" && !request.username && !request.password &&
      !request.port && host.includes(".") && !isIpLiteral && !isLocalHost &&
      requestRoot === sourceRoot && allowedHosts.includes(host);
  } catch {
    return false;
  }
}

/**
 * Install a fail-closed Puppeteer network boundary before page.goto(). Every
 * browser request is explicitly continued only when it stays within the
 * approved provider host set; all other requests are aborted.
 */
export async function installTrustedOfficialPageRequestGuard(page: any, sourceUrl: string): Promise<void> {
  if (!isAllowedOfficialSourceRequest(sourceUrl, sourceUrl)) {
    throw new Error("Official source request guard requires a public HTTPS provider URL.");
  }
  await page.setRequestInterception(true);
  page.on("request", (request: any) => {
    const permitted = isAllowedOfficialSourceRequest(sourceUrl, request.url());
    try {
      const resolution = permitted ? request.continue() : request.abort("blockedbyclient");
      return Promise.resolve(resolution).catch(() => undefined);
    } catch {
      // Never retry a rejected request without interception. Leaving it stalled
      // fails closed and lets the bounded navigation deadline terminate the read.
      return undefined;
    }
  });
}

type VerificationSourceCandidate = Pick<VerificationSource, "title" | "url" | "snippet">;

function reviewSignals(country: string, excerpt: string): VerificationSource["reviewSignals"] {
  const text = excerpt.toLocaleLowerCase();
  const normalizedCountry = country.trim().toLocaleLowerCase();
  return {
    // These are keyword-presence hints for a human reviewer, never eligibility conclusions.
    countryMentioned: normalizedCountry.length > 0 && text.includes(normalizedCountry),
    eligibilityLanguageFound: /\b(eligib(?:le|ility)|available|availability|residen(?:t|ts|cy)|supported countries|country restrictions)\b/i.test(text),
    payoutLanguageFound: /\b(payout|withdraw(?:al|als)|payment method|bank transfer|paypal|payoneer|wise)\b/i.test(text),
    feeLanguageFound: /\b(fee|fees|commission|commissions|charges)\b/i.test(text),
    termsLanguageFound: /\b(terms|conditions|agreement|policy)\b/i.test(text),
  };
}
function officialSourceCandidates(candidateUrl: string, value: unknown): VerificationSourceCandidate[] {
  if (!value || typeof value !== "object" ||
      !Array.isArray((value as {results?: unknown}).results)) return [];
  const sources: VerificationSourceCandidate[] = [];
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

export function registerIncomeSourceVerificationTool(registry: ToolRegistry, search: SearchHandler, readPage: PageReader): void {
  registry.register<VerificationInput, VerificationOutput>({
    name: "income.opportunities.verify.sources",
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
          const candidates = officialSourceCandidates(candidate.url, result);
          const sources = await Promise.all(candidates.map(async (source): Promise<VerificationSource> => {
            try {
              const page = await readPage(source.url, context.signal);
              const sameDomain = sameProviderDomain(candidate.url, page.finalUrl);
              return {
                ...source,
                pageRead: !sameDomain ? "rejected_redirect" : (page.httpStatus !== null && page.httpStatus >= 200 && page.httpStatus < 300 && page.text.trim().length > 0 ? "read" : "unavailable"),
                httpStatus: page.httpStatus,
                pageTitle: sameDomain && page.httpStatus !== null && page.httpStatus >= 200 && page.httpStatus < 300 ? page.title.slice(0, 240) : "",
                evidenceExcerpt: sameDomain && page.httpStatus !== null && page.httpStatus >= 200 && page.httpStatus < 300 ? page.text.replace(/\s+/g, " ").trim().slice(0, 1800) : "",
                reviewSignals: reviewSignals(
                  input.country,
                  sameDomain && page.httpStatus !== null && page.httpStatus >= 200 && page.httpStatus < 300
                    ? page.text.replace(/\s+/g, " ").trim().slice(0, 1800)
                    : "",
                ),
              };
            } catch {
              return { ...source, pageRead: "unavailable", httpStatus: null, pageTitle: "", evidenceExcerpt: "", reviewSignals: reviewSignals(input.country, "") };
            }
          }));
          const readable = sources.some((source) => source.pageRead === "read" && source.evidenceExcerpt.length >= 80);
          return {
            title: candidate.title.trim().slice(0, 240),
            url: new URL(candidate.url).href,
            status: readable ? "official_pages_read_unverified" : sources.length ? "official_source_candidates_found" : "no_official_source_found",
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
          "Pages are read from public URLs and excerpts are evidence candidates only; automated extraction cannot establish legal authority, completeness, freshness or eligibility.",
          "Review signals report keyword presence in the bounded excerpt only. A country mention or payout/fee/terms keyword does not mean the country is supported or that a payout method is available.",
          "A human/account owner must confirm country eligibility, age requirements, supported payout methods, fees and current terms before external commitments.",
          "A provider domain match does not prove that a specific listing, client, recruiter or earning claim is genuine.",
          "No account was created, application submitted, customer contacted, advertisement published, contract accepted or money moved.",
          "Browser interception restricts hostnames but does not pin DNS or prove private-address isolation; deployment must retain network egress controls that block private, loopback and link-local destinations.",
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
          ["official_pages_read_unverified", "official_source_candidates_found", "no_official_source_found", "search_unavailable"].includes(assessment.status) &&
          assessment.sources.length <= 3 &&
          assessment.status === (assessment.sources.some((source) => source.pageRead === "read" && source.evidenceExcerpt.length >= 80)
            ? "official_pages_read_unverified"
            : assessment.sources.length > 0 ? "official_source_candidates_found"
            : assessment.status === "search_unavailable" ? "search_unavailable" : "no_official_source_found") &&
          (assessment.status === "official_pages_read_unverified" || assessment.status === "official_source_candidates_found" ? assessment.sources.length > 0 : assessment.sources.length === 0) &&
          assessment.sources.every((source) => {
            try {
              const url = new URL(source.url);
              return url.protocol === "https:" && !url.username && !url.password &&
                source.title.trim().length > 0 && source.title.length <= 240 &&
                source.snippet.length <= 600 && sameProviderDomain(candidate.url, source.url) &&
                ["read", "unavailable", "rejected_redirect"].includes(source.pageRead) &&
                (source.httpStatus === null || (Number.isInteger(source.httpStatus) && source.httpStatus >= 100 && source.httpStatus <= 599)) &&
                source.pageTitle.length <= 240 && source.evidenceExcerpt.length <= 1800 &&
                source.reviewSignals && Object.keys(source.reviewSignals).length === 5 &&
                Object.values(source.reviewSignals).every((signal) => typeof signal === "boolean") &&
                JSON.stringify(source.reviewSignals) === JSON.stringify(reviewSignals(input.country, source.evidenceExcerpt)) &&
                (source.pageRead === "read" ? source.httpStatus !== null && source.httpStatus >= 200 && source.httpStatus < 300 && source.evidenceExcerpt.length > 0 : source.evidenceExcerpt.length === 0);
            } catch { return false; }
          });
      }) &&
      output.limitations.length === 6,
  });
}
